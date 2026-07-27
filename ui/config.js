const IS_LOCAL = ["localhost", "127.0.0.1"].includes(window.location.hostname); //window.location.hostname = is whateve's in adress bar localhost or deployed website

window.SYNAPSE_CONFIG = {
    SUPABASE_URL: "https://wgdqurykzzseyxwymytq.supabase.co",
    SUPABASE_ANON_KEY: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6IndnZHF1cnlrenpzZXl4d3lteXRxIiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODQ2OTQ5MzAsImV4cCI6MjEwMDI3MDkzMH0.-ftyY5Hi8qKbuIUQZ0gmWoEoChzB5FoO30ZFqWJgLNI",
    API_BASE_URL: IS_LOCAL
        ? "http://localhost:8000"
        : "https://synapse-api-p4qp.onrender.com",//to be filled after Render deploy
};