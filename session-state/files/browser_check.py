# Purpose: Check role pages and 1280px/375px overflow in a local headless Chrome browser.
# Depends on: Selenium, Chrome, and the private environment credentials.
# Called by: a local validation command, never by application code.

import time
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

base_url = "http://127.0.0.1:8000"
env = {}
for line in Path(r"C:\Users\Bhuvan B Krishna\Desktop\data\App\.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        key, value = line.split("=", 1)
        env[key] = value

cookie_jar = urllib.request.HTTPCookieProcessor()
admin_opener = urllib.request.build_opener(cookie_jar)
def post_form(path, data):
    request = urllib.request.Request(base_url + path, data=urllib.parse.urlencode(data).encode("utf-8"), method="POST")
    try:
        with admin_opener.open(request, timeout=10):
            return
    except urllib.error.HTTPError:
        return

post_form("/login", {"email": env["ADMIN_EMAIL"], "password": env["ADMIN_PASSWORD"]})
for email, role in (("general.check@demo.local", "general"), ("nursery.check@demo.local", "nursery")):
    post_form("/users/add", {"email": email, "display_name": role.title() + " Check", "password": "role-check-123", "role": role})

options = Options()
options.binary_location = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
options.add_argument("--headless=new")
options.add_argument("--no-sandbox")
options.add_argument("--disable-dev-shm-usage")
options.add_argument("--disable-gpu")
options.add_argument("--window-size=1280,900")
driver = webdriver.Chrome(options=options)

checks = {
    "admin": (env["ADMIN_EMAIL"], env["ADMIN_PASSWORD"]),
    "kitchen": ("kitchen@demo.local", "demo-pass-123"),
    "assessor": ("assessor@demo.local", "demo-pass-123"),
    "operator": ("operator@demo.local", "demo-pass-123"),
    "recipient": ("recipient@demo.local", "demo-pass-123"),
    "general": ("general.check@demo.local", "role-check-123"),
    "nursery": ("nursery.check@demo.local", "role-check-123"),
}
role_pages = {
    "admin": ["/", "/users", "/settings", "/activity", "/record", "/donations", "/stale", "/batches", "/nurseries", "/sensors", "/profile"],
    "kitchen": ["/", "/record", "/donations", "/sensors", "/activity", "/profile"],
    "assessor": ["/", "/stale", "/profile"],
    "operator": ["/", "/batches", "/nurseries", "/sensors", "/activity", "/profile"],
    "recipient": ["/", "/donations", "/profile"],
    "general": ["/", "/profile", "/choose-role"],
    "nursery": ["/", "/batches", "/nurseries", "/profile"],
}

for role, credentials in checks.items():
    driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    driver.get(base_url + "/login")
    email = driver.find_element(By.NAME, "email")
    password = driver.find_element(By.NAME, "password")
    email.clear()
    email.send_keys(credentials[0])
    password.clear()
    password.send_keys(credentials[1])
    password.submit()
    time.sleep(0.5)
    if role == "admin":
        print("SPLASH_PRESENT=" + str(bool(driver.find_elements(By.ID, "app-splash"))))
        try:
            driver.find_element(By.ID, "app-splash-skip").click()
        except Exception:
            pass
    for path in role_pages[role]:
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False})
        driver.get(base_url + path)
        time.sleep(0.25)
        width = driver.execute_script("return document.documentElement.scrollWidth")
        viewport = driver.execute_script("return window.innerWidth")
        print(f"DESKTOP1280 role={role} path={path} width={width} viewport={viewport}")
        if width > viewport:
            print(f"OVERFLOW role={role} path={path} desktop")
    for path in role_pages[role]:
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width": 375, "height": 812, "deviceScaleFactor": 1, "mobile": True})
        driver.get(base_url + path)
        time.sleep(0.25)
        width = driver.execute_script("return document.documentElement.scrollWidth")
        viewport = driver.execute_script("return window.innerWidth")
        print(f"MOBILE375 role={role} path={path} width={width} viewport={viewport}")
        if width > viewport:
            print(f"OVERFLOW role={role} path={path} mobile375")
    driver.delete_all_cookies()

driver.quit()
