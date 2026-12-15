// The API serves this page itself, except on the static Vercel copy, which calls the API on Railway.
window.ORDINAL_API = location.hostname.endsWith(".vercel.app") ? "https://ordinal-production-c44e3ceb.up.railway.app" : "";
