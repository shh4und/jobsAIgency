from browser_use import Browser, BrowserProfile
from src.config import settings

browser_profile = BrowserProfile(
    executable_path=settings.CHROMIUM_EXECUTABLE_PATH,
    user_data_dir=settings.CHROMIUM_USER_DATA_DIR,
    headless=False,
)

browser = Browser(browser_profile=browser_profile)
