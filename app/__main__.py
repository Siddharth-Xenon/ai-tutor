"""``python -m app`` starts the server on http://127.0.0.1:8000."""

import uvicorn


def main() -> None:
    uvicorn.run("app.main:create_app", factory=True, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
