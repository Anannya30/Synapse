import asyncio
import os
import subprocess
import sys
import time
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import asyncpg  # type: ignore[import-untyped]
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from packages.runtime.database import get_session
from packages.runtime.integration_repository import IntegrationRepository as Repo
from packages.runtime.integration_service import (
    DuplicateIntegrationError,
    IntegrationNotFoundError,
    InvalidTransitionError,
    Status,
    metadata_for_storage,
    provider_name,
    validate_transition,
)
from packages.runtime.models import UserIntegration as Row
from packages.runtime.models import Workflow, WorkflowEvent, WorkflowStep
from packages.shared.config import config
from services.api import auth, main

A, B = str(uuid4()), str(uuid4())
issuer = "https://project.invalid/auth/v1"
key = ec.generate_private_key(ec.SECP256R1())


def bearer(user: str = A, **changes: Any) -> str:
    claims = {
        "sub": user,
        "aud": "authenticated",
        "role": "authenticated",
        "exp": int(time.time()) + 300,
        "iss": issuer,
        **changes,
    }
    return "Bearer " + jwt.encode(
        {k: v for k, v in claims.items() if v is not None},
        key,
        algorithm="ES256",
        headers={"kid": "local"},
    )


@pytest.fixture
def jwks(monkeypatch):
    monkeypatch.setattr(config, "SUPABASE_URL", "https://project.invalid/")
    client = jwt.PyJWKClient("https://project.invalid/keys")
    public = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    fetch = Mock(return_value={"keys": [{**public, "kid": "local", "alg": "ES256"}]})
    monkeypatch.setattr(client, "fetch_data", fetch)
    monkeypatch.setattr(auth, "_jwks_client", client)
    return fetch


@pytest.mark.parametrize(
    "change",
    [
        {"exp": 1},
        {"exp": None},
        {"aud": "other"},
        {"iss": "other"},
        {"sub": None},
        {"sub": 1},
        {"sub": "bad"},
        {"sub": ""},
        {"role": "anon"},
        {"role": "service_role"},
        {"is_anonymous": True},
        {"role": None},
    ],
)
def test_auth_claims(jwks, change):
    with pytest.raises(HTTPException) as exc:
        auth.require_user(bearer(**change))
    assert exc.value.status_code == 401


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Basic x",
        "Bearer ",
        "Bearer bad",
        "Bearer " + jwt.encode({}, os.urandom(32)),
        "Bearer "
        + jwt.encode(
            {},
            ec.generate_private_key(ec.SECP256R1()),
            algorithm="ES256",
            headers={"kid": "local"},
        ),
    ],
)
def test_auth_header(jwks, header):
    with pytest.raises(HTTPException) as exc:
        auth.require_user(header)
    assert exc.value.status_code == 401


def test_auth_recovery(jwks):
    jwks.side_effect = [jwt.PyJWKClientConnectionError(), jwks.return_value]
    with pytest.raises(HTTPException) as exc:
        auth.require_user(bearer())
    assert exc.value.status_code == 503
    assert auth.require_user(bearer()) == A


@pytest.mark.parametrize("name", ["", " ", "GitHub", "github ", "gmail", None])
def test_service_provider(name):
    with pytest.raises(ValueError):
        provider_name(name)


@pytest.mark.parametrize(
    "data",
    [
        {"token": "x"},
        {"password": "x"},
        {"account_type": "x" * 5000},
        {"account_type": []},
        {"access_token": {}},
        [],
    ],
)
def test_service_metadata(data):
    with pytest.raises(ValueError):
        metadata_for_storage(data)


@pytest.mark.parametrize("source", list(Status))
@pytest.mark.parametrize("target", list(Status))
def test_service_transition(source, target):
    valid = {
        "pending": ["active", "error", "disconnected"],
        "active": ["error", "disconnected"],
        "error": ["pending", "disconnected"],
        "disconnected": ["pending"],
    }
    if target in valid[source]:
        validate_transition(source, target, verified=True)
    else:
        with pytest.raises(InvalidTransitionError):
            validate_transition(source, target, verified=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"user_id": None},
        {"user_id": ""},
        {"user_id": " \t"},
        {"provider": None},
        {"provider": "GITHUB"},
        {"status": "unknown"},
        {"status": None},
        {"provider_metadata": None},
        {"provider_metadata": {"secret": "x"}},
        {},
    ],
)
async def test_model_constraints(db_session, bad):
    params = {"user_id": A, "provider": "github"}
    await db_session.execute(insert(Row).values(**params))
    with pytest.raises(IntegrityError):
        await db_session.execute(
            insert(Row).values(**{**params, "user_id": B if bad else A, **bad})
        )
    await db_session.rollback()
    assert not await Repo(db_session).list_for_user(A)


@pytest.mark.asyncio
async def test_model_defaults(db_session):
    repo = Repo(db_session)
    a, b = [await repo.create_integration(u, "github") for u in (A, B)]
    assert isinstance(a.id, UUID) and a.id != b.id
    assert a.provider_metadata == {} and a.provider_metadata is not b.provider_metadata
    assert (
        a.status == "pending" and a.created_at.tzinfo and a.updated_at == a.created_at
    )
    assert a.connected_at is a.disconnected_at is None


@pytest.mark.asyncio
async def test_repository_lifecycle(db_session):
    r = Repo(db_session)
    a = await r.create_integration(A, "github")
    created = a.created_at
    with pytest.raises(DuplicateIntegrationError):
        await r.create_integration(A, "github")
    with pytest.raises(InvalidTransitionError):
        await r.update_integration(A, a.id, status=Status.ACTIVE)
    await r.record_verified_connection(A, a.id)
    assert a.connected_at and a.status == "active"
    await r.update_integration(
        A, a.id, status=Status.ERROR, provider_metadata={"account_type": "User"}
    )
    assert (await r.get_by_provider(A, "github")).provider_metadata == {
        "account_type": "User"
    }
    await r.disconnect_integration(A, a.id)
    stamp = a.disconnected_at
    assert stamp and a.created_at == created < a.updated_at
    assert (await r.disconnect_integration(A, a.id)).disconnected_at == stamp
    await r.update_integration(A, a.id, status=Status.PENDING)
    assert a.connected_at is a.disconnected_at is None


@pytest.mark.asyncio
async def test_repository_invalid(db_session):
    r = Repo(db_session)
    for owner, provider in [("", "github"), (None, "github"), (A, "other")]:
        with pytest.raises(ValueError):
            await r.create_integration(owner, provider)
    with pytest.raises(ValueError):
        await r.create_integration(A, "github", provider_metadata={"secret": "x"})
    with pytest.raises(ValueError):
        await r.get_by_id(A, None)
    for field in [
        "id",
        "created_at",
        "user_id",
        "provider",
        "provider_username",
        "provider_account_id",
    ]:
        with pytest.raises(TypeError):
            await r.update_integration(A, uuid4(), **{field: B})
    for op in (r.update_integration, r.disconnect_integration):
        with pytest.raises(IntegrationNotFoundError):
            await op(A, uuid4())
    assert not await r.list_for_user(A)


@pytest.mark.asyncio
@pytest.mark.parametrize("owner,other", [(A, B), (B, A)])
async def test_security_matrix(db_session, owner, other):
    r = Repo(db_session)
    a, b = [await r.create_integration(u, "github") for u in (owner, other)]
    a.provider_username = b.provider_username = "shared"
    a.provider_account_id = b.provider_account_id = "1"
    a.installation_id = b.installation_id = "2"
    await db_session.flush()
    assert await r.list_for_user(owner) == [a]
    assert await r.get_by_id(owner, a.id) is a
    assert await r.get_by_id(owner, b.id) is None
    assert await r.get_by_provider(owner, "github") is a
    for op in (
        r.disconnect_integration,
        r.record_verified_connection,
        r.update_integration,
    ):
        with pytest.raises(IntegrationNotFoundError):
            await op(owner, b.id)
    await r.update_integration(owner, a.id, status=Status.ERROR)
    await r.disconnect_integration(owner, a.id)
    await db_session.refresh(b)
    assert b.status == "pending" and b.disconnected_at is None


@pytest_asyncio.fixture
async def clean(session_factory):
    try:
        yield session_factory
    finally:
        async with session_factory.begin() as s:
            await s.execute(delete(Row).where(Row.user_id.in_([A, B])))


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["duplicate", "different", "transition", "read"])
async def test_concurrency(clean, case):
    async def create(u):
        async with clean.begin() as s:
            try:
                return await Repo(s).create_integration(u, "github")
            except DuplicateIntegrationError:
                assert len(await Repo(s).list_for_user(u)) == 1
                return None

    a, b = await asyncio.gather(create(A), create(A if case == "duplicate" else B))
    if case == "duplicate":
        assert (a is None) != (b is None)
        return
    assert a.user_id == A and b.user_id == B
    if case == "transition":
        barrier = asyncio.Barrier(2)

        async def change(active):
            async with clean.begin() as s:
                r = Repo(s)
                stale = await r.get_by_id(A, a.id)
                assert stale.status == "pending"
                await barrier.wait()
                try:
                    if active:
                        await r.record_verified_connection(A, a.id)
                    else:
                        await r.disconnect_integration(A, a.id)
                except InvalidTransitionError:
                    assert active

        await asyncio.gather(change(True), change(False))
        async with clean() as s:
            assert (await Repo(s).get_by_id(A, a.id)).status == "disconnected"
    if case == "read":

        async def read(u):
            async with clean() as s:
                return [item.user_id for item in await Repo(s).list_for_user(u)]

        assert await asyncio.gather(read(A), read(B)) == [[A], [B]]


@pytest_asyncio.fixture
async def client(clean, jwks):
    async def session():
        async with clean() as s:
            yield s

    main.app.dependency_overrides[get_session] = session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=main.app), base_url="http://localhost"
        ) as c:
            yield c
    finally:
        main.app.dependency_overrides.pop(get_session)


@pytest.mark.asyncio
async def test_api_routes(client, clean):
    paths = main.app.openapi()["paths"]
    for path in ("/integrations", "/integrations/{integration_id}"):
        assert list(paths[path]) == ["get"]
        address = path.replace("{integration_id}", str(uuid4()))
        for value in ["", "Bearer bad", bearer(exp=1)]:
            assert (
                await client.get(address, headers={"Authorization": value})
            ).status_code == 401
        assert (await client.get(address)).status_code == 401
    client.headers["Authorization"] = bearer()
    assert (await client.get("/integrations")).json() == {"integrations": []}
    assert (await client.get("/integrations/bad")).status_code == 422
    async with clean.begin() as s:
        row = await Repo(s).create_integration(
            A, "github", provider_metadata={"account_type": "Organization"}
        )
        await Repo(s).record_verified_connection(A, row.id)
    detail = await client.get(f"/integrations/{row.id}")
    assert detail.status_code == 200 and detail.json()["status"] == "active"
    assert set(detail.json()) == {
        "id",
        "provider",
        "status",
        "created_at",
        "updated_at",
        "connected_at",
        "disconnected_at",
    }
    assert (await client.get("/integrations")).json() == {
        "integrations": [detail.json()]
    }


@pytest.mark.asyncio
async def test_security_api(client, clean):
    async with clean.begin() as s:
        a, b = [await Repo(s).create_integration(u, "github") for u in (A, B)]
    for own, other in [(a, b), (b, a)]:
        client.headers.update(
            {"Authorization": bearer(own.user_id), "X-User-ID": other.user_id}
        )
        query = (
            f"?user_id={other.user_id}&provider_username=shared&provider_account_id=1"
        )
        denied = await client.get(f"/integrations/{other.id}" + query)
        missing = await client.get(f"/integrations/{uuid4()}")
        assert (
            denied.status_code == missing.status_code == 404
            and denied.json() == missing.json()
        )
        assert [
            x["id"]
            for x in (await client.get("/integrations" + query)).json()["integrations"]
        ] == [str(own.id)]


@pytest.mark.asyncio
async def test_api_failure(client, monkeypatch):
    async def unavailable(*args):
        raise SQLAlchemyError("internal")

    monkeypatch.setattr(Repo, "list_for_user", unavailable)
    response = await client.get("/integrations", headers={"Authorization": bearer()})
    assert response.status_code == 503 and "internal" not in response.text


@pytest_asyncio.fixture
async def migration_db():
    url = config.async_database_url.replace("postgresql+asyncpg:", "postgresql:")
    name = "synapse_test_" + uuid4().hex
    admin = await asyncpg.connect(url)
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            yield url.rsplit("/", 1)[0] + "/" + name
        finally:
            await admin.execute(f"DROP DATABASE {name}")
    finally:
        await admin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [True, False])
async def test_migration(migration_db, existing):
    def migrate(*args):
        subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            env={**os.environ, "DATABASE_URL": migration_db},
            check=True,
            capture_output=True,
        )

    db = await asyncpg.connect(migration_db)
    try:
        previous = "1a196a444dcc"
        if existing:
            migrate("upgrade", previous)
            await db.execute(
                """INSERT INTO workflows(id,user_id,status,plan,dag,context,created_at,updated_at)
            VALUES($1,$2,'COMPLETED','{}','{}','{}',now(),now())""",
                uuid4(),
                A,
            )
            old = await db.fetch("SELECT * FROM workflows")
        migrate("upgrade", "head")
        assert (
            await db.fetchval(
                "SELECT count(*) FROM pg_indexes WHERE tablename='user_integrations'"
            )
            == 2
        )
        constraints = {
            r[0]
            for r in await db.fetch(
                "SELECT conname FROM pg_constraint WHERE conrelid='user_integrations'::regclass"
            )
        }
        assert {
            "uq_user_integrations_owner_provider",
            "user_integrations_pkey",
            *(
                "ck_user_integrations_" + n
                for n in ["provider", "owner", "status", "metadata"]
            ),
        } <= constraints
        if existing:
            assert old == await db.fetch("SELECT * FROM workflows")
            migrate("downgrade", previous)
            assert await db.fetchval("SELECT to_regclass('user_integrations')") is None
            assert old == await db.fetch("SELECT * FROM workflows")
            migrate("upgrade", "head")
            assert old == await db.fetch("SELECT * FROM workflows")
        migrate("check")
    finally:
        await db.close()


def test_regression_notes(session_factory, jwks, monkeypatch):
    from packages.gateway_core.planner_models import WorkflowPlan
    from packages.runtime.database import SessionLocal, engine
    from packages.runtime.executor import StepExecutor
    from packages.runtime.repository import WorkflowRepository
    from packages.runtime.worker import WorkflowWorker

    monkeypatch.setenv("MCP_SERVERS_PATH", "config/mcp-servers.prod.yaml")
    monkeypatch.setattr(main, "ensure_running", lambda gateway: None)

    async def exercise():
        try:
            async with (
                main.lifespan(main.app),
                AsyncClient(
                    transport=ASGITransport(app=main.app), base_url="http://localhost"
                ) as c,
            ):
                monkeypatch.setattr(
                    main.app.state.planner,
                    "generate_valid_plan",
                    lambda *args: WorkflowPlan.model_validate(
                        {
                            "steps": [
                                {
                                    "id": "one",
                                    "tool": "notes::list_notes",
                                    "args": {},
                                    "depends_on": [],
                                }
                            ]
                        }
                    ),
                )
                c.headers["Authorization"] = bearer()
                workflow = (
                    await c.post("/workflows", json={"task": "list notes"})
                ).json()["workflow_id"]
                path = "/workflows/" + workflow
                async with SessionLocal() as s:
                    r = WorkflowRepository(s)
                    w = await r.get_workflow(UUID(workflow))
                    worker = WorkflowWorker(r, StepExecutor(main.app.state.gateway))
                    assert await worker.process_workflow(w)
                    await r.maybe_complete_workflow(w)
                detail = (await c.get(path)).json()
                assert (
                    detail["status"] == "COMPLETED"
                    and detail["steps"][0]["output"] is not None
                )
                assert (await c.get(path + "/events")).json()
                assert (await c.get("/workflows")).json()[0]["workflow_id"] == workflow
                c.headers["Authorization"] = bearer(B)
                assert (
                    (await c.get(path)).status_code
                    == (await c.get(path + "/events")).status_code
                    == 404
                )
                assert (await c.get("/workflows")).json() == []
        finally:
            async with SessionLocal.begin() as s:
                ids = select(Workflow.id).where(Workflow.user_id == A)
                for table in [WorkflowStep, WorkflowEvent]:
                    await s.execute(delete(table).where(table.workflow_id.in_(ids)))
                await s.execute(delete(Workflow).where(Workflow.user_id == A))
            await engine.dispose()

    # Windows subprocess transports need a Proactor loop.
    with asyncio.Runner(
        loop_factory=asyncio.ProactorEventLoop
        if sys.platform == "win32"
        else asyncio.new_event_loop
    ) as runner:
        runner.run(exercise())


@pytest.mark.asyncio
async def test_regression_retry_dead_letter(db_session):
    from packages.runtime.errors import ErrorType
    from packages.runtime.models import DeadLetterStep
    from packages.runtime.repository import WorkflowRepository

    r = WorkflowRepository(db_session)
    w = await r.create_workflow(Workflow(user_id=A, plan={}, dag={}))
    wid = w.id
    try:
        step = WorkflowStep(
            workflow_id=wid,
            step_id="one",
            tool_name="notes::list_notes",
            max_attempts=2,
        )
        db_session.add(step)
        await db_session.commit()
        await r.mark_step_failed(step, "timeout", ErrorType.TRANSIENT)
        assert step.status == "PENDING" and step.retry_after
        await r.mark_step_failed(step, "timeout", ErrorType.TRANSIENT)
        assert step.status == "FAILED" and step.retry_after is None
        dead = await db_session.scalar(
            select(DeadLetterStep).where(DeadLetterStep.workflow_id == wid)
        )
        assert (
            dead.original_step_id == step.id and dead.all_attempts["attempt_count"] == 2
        )
    finally:
        await db_session.rollback()
        for table in [DeadLetterStep, WorkflowStep]:
            await db_session.execute(delete(table).where(table.workflow_id == wid))
        await db_session.execute(delete(Workflow).where(Workflow.id == wid))
        await db_session.commit()


@pytest.mark.asyncio
async def test_regression_invalid_args():
    from unittest.mock import AsyncMock

    from packages.runtime.executor import StepExecutor

    gateway = AsyncMock()
    gateway.get_tool_schema.return_value = {"type": "object", "required": ["note"]}
    result = await StepExecutor(gateway).execute_step(
        WorkflowStep(tool_name="notes::add_note", tool_args={})
    )
    assert not result.success
    gateway.call_tool.assert_not_awaited()


@pytest.mark.asyncio
async def test_repository_rollback(session_factory):
    async with session_factory() as s:
        with pytest.raises(ValueError):
            async with s.begin():
                repo = Repo(s)
                a = await repo.create_integration(A, "github")
                await repo.update_integration(
                    A, a.id, provider_metadata={"unexpected": "x"}
                )
        assert await repo.list_for_user(A) == []


def test_auth_jwks_invalid_response(jwks):
    jwks.return_value = {"keys": []}
    with pytest.raises(HTTPException) as exc:
        auth.require_user(bearer())
    assert exc.value.status_code == 503
