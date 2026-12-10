from pydantic import SecretStr


def auth_headers(mode: str, key: SecretStr | None) -> dict[str, str]:
    if mode == "none":
        return {}
    if key is None:
        raise ValueError("Model provider credentials are missing")
    if mode == "api-key":
        return {"api-key": key.get_secret_value()}
    return {"Authorization": f"Bearer {key.get_secret_value()}"}
