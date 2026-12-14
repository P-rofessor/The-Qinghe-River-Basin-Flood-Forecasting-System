"""Exercise a disposable test instance only. Creates and signs a product."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.goto("http://127.0.0.1:8000/", wait_until="domcontentloaded")
    loc = page.locator
    expect(loc("#msg")).to_have_text("已连接")
    loc("#event").select_option("event2")
    loc("#ingest summary").first.click()
    loc("#csv").set_input_files("data/events/event2.csv")
    loc("#upload").click()
    expect(loc("#quality")).to_contain_text("正常")
    loc("#start").click()
    expect(loc("#summary")).to_contain_text("867.73")
    expect(loc("#plot")).to_be_visible()
    loc("#signer").fill("CI")
    loc("#sign").click()
    expect(loc("#summary")).to_contain_text("CI")
    page.screenshot(path="results/product.png", full_page=True)
    loc("#replay").click()
    expect(loc("#summary")).to_contain_text("完全一致")
    loc("#ensemble").click()
    expect(loc("#prob")).to_contain_text("多进程", timeout=60000)
    expect(loc("#fan")).to_be_visible()
    page.screenshot(path="results/ensemble.png", full_page=True)
    browser.close()
