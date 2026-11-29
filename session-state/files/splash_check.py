# Purpose: Verify splash session behavior and reduced-motion emulation in Chrome.
# Depends on: Selenium, Chrome, and private admin credentials.
# Called by: a local validation command.

import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

env = {}
for line in Path(r"C:\Users\Bhuvan B Krishna\Desktop\data\App\.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        key, value = line.split("=", 1)
        env[key] = value

options = Options()
options.binary_location = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
options.add_argument("--headless=new")
options.add_argument("--no-sandbox")
options.add_argument("--disable-dev-shm-usage")

driver = webdriver.Chrome(options=options)
driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
driver.get("http://127.0.0.1:8000/login")
email = driver.find_element(By.NAME, "email")
password = driver.find_element(By.NAME, "password")
email.send_keys(env["ADMIN_EMAIL"])
password.send_keys(env["ADMIN_PASSWORD"])
password.submit()
time.sleep(0.5)
print("REDUCED_SPLASH=" + str(bool(driver.find_elements(By.ID, "app-splash"))))
try:
    driver.find_element(By.ID, "app-splash-skip").click()
except Exception:
    pass
time.sleep(0.4)
driver.refresh()
time.sleep(0.5)
print("RELOAD_SPLASH=" + str(bool(driver.find_elements(By.ID, "app-splash"))))
driver.quit()
