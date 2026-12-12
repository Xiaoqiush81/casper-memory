import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.getenv("CASPER_HOST", "127.0.0.1"),
        port=int(os.getenv("CASPER_PORT", "8787")),
        reload=False,
    )
