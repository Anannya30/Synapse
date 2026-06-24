from jsonschema import validate

def validate_tool_args(schema : dict , args:dict):
    validate(instance=args , schema = schema)