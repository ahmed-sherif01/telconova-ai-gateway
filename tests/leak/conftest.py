import pytest

from tests.leak.stack import LIVE, MOCK_EXTERNAL, MOCK_TRUSTED, load_env, log_window, reset_mock


@pytest.fixture(scope="module")
def secrets() -> dict[str, str]:
    env = load_env()
    missing = [key for key in ("CHAT_APP_API_KEY", "TOOLS_API_TOKEN") if not env.get(key)]
    if missing:
        pytest.fail(f".env is missing {', '.join(missing)}")
    return env


@pytest.fixture(scope="module")
def since() -> str:
    return log_window()


@pytest.fixture(autouse=True)
def clean_mocks() -> None:
    if LIVE:
        return
    reset_mock(MOCK_TRUSTED)
    reset_mock(MOCK_EXTERNAL)
