"""Optional dev check with installed headless Chrome + websockets; no app dependency.

Start dashboard/server.py first. Uses an isolated temporary browser profile.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]


def contrast(first, second):
    def luminance(value):
        value = value.strip().lstrip('#')
        if len(value) == 3:
            value = ''.join(c * 2 for c in value)
        rgb = [int(value[i:i + 2], 16) / 255 for i in [0, 2, 4]]
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
        return sum(a * b for a, b in zip(linear, [.2126, .7152, .0722]))
    low, high = sorted([luminance(first), luminance(second)])
    return round((high + .05) / (low + .05), 3)


class CDP:
    def __init__(self, ws):
        self.ws, self.next_id, self.session = ws, 0, None
        self.errors = []

    def call(self, method, params=None, browser=False):
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params or {}}
        if self.session and not browser:
            message["sessionId"] = self.session
        self.ws.send(json.dumps(message))
        while True:
            response = json.loads(self.ws.recv(timeout=25))
            if response.get("method") == "Runtime.exceptionThrown":
                self.errors.append(response["params"]["exceptionDetails"].get("exception", {}).get("description", "Runtime exception"))
            if response.get("method") == "Runtime.consoleAPICalled" and response["params"]["type"] == "error":
                self.errors.append(str(response["params"]["args"]))
            if response.get("id") == message["id"]:
                if "error" in response:
                    raise RuntimeError(str(response["error"]))
                return response.get("result", {})

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in result:
            raise RuntimeError(str(result["exceptionDetails"]))
        return result.get("result", {}).get("value")

    def wait(self, expression):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                if self.evaluate(expression):
                    return True
            except RuntimeError as exc:
                if 'context' not in str(exc).lower():
                    raise
            time.sleep(.06)
        raise RuntimeError('UI wait timed out: ' + expression)

    def click(self, selector):
        rect = self.evaluate("(()=>{const e=document.querySelector(" + json.dumps(selector) + ");e.scrollIntoView({block:'center',behavior:'instant'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()")
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "button": "left", "clickCount": 1, **rect})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "button": "left", "clickCount": 1, **rect})

    def navigate(self, route):
        previous = self.evaluate('performance.timeOrigin')
        self.call("Page.navigate", {"url": "http://127.0.0.1:8765/?ui-check=" + str(self.next_id) + route})
        view = route.lstrip('#').split('?')[0]
        self.wait("performance.timeOrigin!==" + str(previous) + " && document.readyState==='complete' && document.querySelector('#content')?.dataset.view===" + json.dumps(view) + " && document.querySelector('#content')?.getAttribute('aria-busy')==='false' && !document.querySelector('.error-state')")
        self.evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')

    def screenshot(self, name):
        folder = ROOT / "output" / "dashboard"
        folder.mkdir(parents=True, exist_ok=True)
        result = self.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        path = folder / name
        path.write_bytes(base64.b64decode(result["data"]))
        return path.relative_to(ROOT).as_posix()


def run():
    browsers = [Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")]
    executable = next((p for p in browsers if p.exists()), None)
    if not executable:
        raise RuntimeError("No installed Chrome/Edge found")
    (ROOT / "tmp").mkdir(exist_ok=True)
    report = {"browser": str(executable), "mode": "headless isolated profile; native CUA unavailable",
              "checks": [], "screenshots": [], "status": "FAILED"}
    process = None
    with tempfile.TemporaryDirectory(prefix="dashboard-browser-", dir=ROOT / "tmp") as temporary:
        profile = Path(temporary) / "profile"
        stderr = (Path(temporary) / "chrome.log").open("wb")
        try:
            args = [str(executable), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                    "--disable-background-networking", "--disable-extensions", "--disable-sync", "--disable-component-update",
                    "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank"]
            process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=stderr,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            active = profile / "DevToolsActivePort"
            deadline = time.monotonic() + 15
            while not active.exists():
                if time.monotonic() > deadline or process.poll() is not None:
                    raise RuntimeError("Headless browser did not expose DevTools port")
                time.sleep(.1)
            port, websocket_path = active.read_text().splitlines()[:2]
            with connect(f"ws://127.0.0.1:{port}{websocket_path}", max_size=32 * 1024 * 1024) as ws:
                c = CDP(ws)
                target = c.call("Target.createTarget", {"url": "about:blank"}, browser=True)
                c.session = c.call("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True}, browser=True)["sessionId"]
                c.call("Runtime.enable"); c.call("Page.enable")
                download_directory = Path(temporary) / 'downloads'
                download_directory.mkdir()
                c.call('Browser.setDownloadBehavior', {'behavior': 'allow', 'downloadPath': str(download_directory)}, browser=True)
                c.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 1040, "deviceScaleFactor": 1, "mobile": False})
                c.navigate("#overview?split=Train")
                report['serving_id'] = c.evaluate("fetch('/api/meta').then(r=>r.json()).then(r=>r.serving_id)")
                import hashlib
                report['dashboard_code_sha256'] = {name: hashlib.sha256((ROOT / 'dashboard' / name).read_bytes()).hexdigest()
                                                    for name in ['index.html', 'styles.css', 'app.js', 'server.py']}
                assert c.evaluate("document.querySelector('.kpi-value').textContent") == "7.786"
                assert c.evaluate("document.documentElement.scrollWidth<=innerWidth")
                report["checks"].append("Desktop overview: real Train KPI, charts, no horizontal overflow")
                report["screenshots"].append(c.screenshot("overview-desktop.png"))
                def check_contrast(theme):
                    tokens = c.evaluate("(()=>{const s=getComputedStyle(document.documentElement);return Object.fromEntries(['text','surface','surface-alt','muted','subtle','primary','primary-soft','positive-text','positive-bg','negative-text','negative-bg','neutral-text','neutral-bg','positive','negative','neutral'].map(k=>[k,s.getPropertyValue('--'+k).trim()]));})()")
                    ratios = {}
                    for text, background in [('text','surface'),('muted','surface-alt'),('subtle','surface-alt'),('primary','primary-soft'),('positive-text','positive-bg'),('negative-text','negative-bg'),('neutral-text','neutral-bg')]:
                        ratios[text+'/'+background] = contrast(tokens[text], tokens[background])
                        assert ratios[text+'/'+background] >= 4.5, (theme, text, ratios)
                    for fill in ['positive','negative','neutral']:
                        ratios[fill+'/surface-chart'] = contrast(tokens[fill], tokens['surface'])
                        assert ratios[fill+'/surface-chart'] >= 3, (theme, fill, ratios)
                    report.setdefault('contrast_ratios', {})[theme] = ratios
                check_contrast('light')
                c.click('.bar-segment[data-aspect="CAMERA"][data-sentiment="Negative"]')
                c.wait("document.querySelector('#review-results')?.getAttribute('aria-busy')==='false'")
                assert c.evaluate("document.querySelector('#aspect-filter').value==='CAMERA' && document.querySelector('#sentiment-filter').value==='Negative'")
                assert c.evaluate("document.querySelector('.results-header').textContent.includes('627 review')")
                report["checks"].append("Chart drill-down: CAMERA/Negative -> 627 matching Train reviews")
                first_id = c.evaluate("document.querySelector('.review-card [data-review]').dataset.review")
                c.click('.review-card [data-review]')
                c.wait("document.querySelector('#detail-dialog')?.open && !!document.querySelector('.detail-quote')")
                assert c.evaluate("document.querySelector('.detail-lineage').textContent.includes(" + json.dumps(first_id) + ")")
                for _ in range(7):
                    c.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                    c.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                assert c.evaluate("document.querySelector('#detail-dialog').contains(document.activeElement)")
                report["screenshots"].append(c.screenshot("review-detail.png"))
                c.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
                c.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
                c.wait("!document.querySelector('#detail-dialog').open")
                assert c.evaluate("document.activeElement.dataset.review") == first_id
                report["checks"].append("Review dialog: complete evidence/lineage, Tab contained, Escape closes, focus restored")
                c.click('#export-button')
                deadline = time.monotonic() + 10
                exported = download_directory / 'reviewlens-reviews-train.json'
                while not exported.exists() and time.monotonic() < deadline:
                    time.sleep(.08)
                downloaded = json.loads(exported.read_text(encoding='utf-8'))
                assert downloaded['label_origin'] == 'dataset_annotation'
                assert downloaded['data']['total'] == len(downloaded['data']['reviews']) == 627
                assert all(any(a['aspect'] == 'CAMERA' and a['sentiment'] == 'Negative' for a in r['annotations']) for r in downloaded['data']['reviews'])
                report['checks'].append('Export downloads all 627 filtered annotations, not only the current page')
                c.evaluate("document.querySelector('#aspect-filter').value='OTHERS';document.querySelector('#aspect-filter').dispatchEvent(new Event('change',{bubbles:true}))")
                c.wait("document.querySelector('#review-results').getAttribute('aria-busy')==='false'")
                assert c.evaluate("document.querySelector('#sentiment-filter').disabled && document.querySelector('#sentiment-filter').value==='All'")
                assert c.evaluate("document.querySelector('.results-header').textContent.includes('1.694 review')")
                c.evaluate("document.querySelector('#review-search').value='ZZZ_NO_MATCH_12345';document.querySelector('#review-search').dispatchEvent(new Event('input',{bubbles:true}))")
                c.wait("!!document.querySelector('#review-results .empty-state')")
                c.click('#review-results [data-action="reset"]')
                c.wait("document.querySelector('#review-results')?.getAttribute('aria-busy')==='false' && document.querySelector('.results-header')?.textContent.includes('7.786 review')")
                report["checks"].append("OTHERS has no sentiment filter; empty search and reset recover correctly")
                ids_before = c.evaluate("[...document.querySelectorAll('.review-card [data-review]')].map(x=>x.dataset.review)")
                c.click('.pagination [data-page="2"]')
                c.wait("document.querySelector('.pagination-info')?.textContent.includes('Trang 2')")
                ids_after = c.evaluate("[...document.querySelectorAll('.review-card [data-review]')].map(x=>x.dataset.review)")
                assert not set(ids_before) & set(ids_after)
                report["checks"].append("Review pagination returns disjoint pages")
                report["screenshots"].append(c.screenshot("review-explorer.png"))
                c.navigate("#quality?split=Train")
                assert c.evaluate("document.querySelector('#split-select').disabled")
                assert c.evaluate("document.querySelectorAll('.pair-card').length") == 26
                report["screenshots"].append(c.screenshot("quality-desktop.png"))
                report["checks"].append("Quality scope fixed to whole corpus, 26 actual candidate pairs available")
                c.navigate("#source?split=Train")
                assert c.evaluate("document.querySelectorAll('.hash-block').length") == 4
                report["screenshots"].append(c.screenshot("source-desktop.png"))
                assert c.evaluate("document.querySelectorAll('#runs-history [data-run]').length") >= 1
                c.click('#runs-history [data-run]')
                c.wait("document.querySelector('#detail-dialog')?.open && document.querySelector('#dialog-body')?.textContent.includes('events.jsonl')")
                report['screenshots'].append(c.screenshot('pipeline-run.png'))
                c.click('#dialog-close')
                report['checks'].append('Real pipeline run history and per-stage artifact/actions visible in source view')
                c.click('#theme-button')
                assert c.evaluate("document.documentElement.dataset.theme") == "dark"
                c.wait("getComputedStyle(document.querySelector('#navigation [aria-current=page]')).color==='rgb(138, 169, 255)'")
                check_contrast('dark')
                report["screenshots"].append(c.screenshot("source-dark.png"))
                c.click('#theme-button')
                c.wait("getComputedStyle(document.querySelector('#navigation [aria-current=page]')).color==='rgb(30, 64, 175)'")
                report["checks"].append("Source lineage and light/dark theme switching")
                report["checks"].append("Measured semantic text contrast >=4.5:1 and chart fills >=3:1 in both themes")
                c.call("Emulation.setDeviceMetricsOverride", {"width": 375, "height": 812, "deviceScaleFactor": 1, "mobile": True})
                c.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
                c.navigate("#overview?split=Train")
                assert c.evaluate("document.documentElement.scrollWidth<=innerWidth")
                assert c.evaluate("document.querySelectorAll('.kpi-card').length===4 && !document.querySelector('.skeleton') && document.querySelector('.kpi-value').textContent==='7.786'")
                assert c.evaluate("getComputedStyle(document.querySelector('.sidebar')).visibility") == "hidden"
                report["screenshots"].append(c.screenshot("overview-mobile.png"))
                for split, count in [('Dev', '1.112'), ('Test', '2.224'), ('All', '11.122'), ('Train', '7.786')]:
                    c.evaluate("document.querySelector('#split-select').value=" + json.dumps(split) + ";document.querySelector('#split-select').dispatchEvent(new Event('change',{bubbles:true}))")
                    c.wait("document.querySelector('#content')?.dataset.view==='overview' && document.querySelector('.kpi-value')?.textContent===" + json.dumps(count))
                    assert c.evaluate("!document.querySelector('#test-notice').hidden") == (split in ['Test', 'All'])
                report['checks'].append('Global split selector refreshes all real counts and scopes Test/All notices')
                c.click('#menu-button')
                assert c.evaluate("document.querySelector('.app-shell').inert && document.querySelector('#sidebar').classList.contains('is-open')")
                c.click('#navigation [data-route="reviews"]')
                c.wait("document.querySelector('#review-results')?.getAttribute('aria-busy')==='false'")
                assert c.evaluate("!document.querySelector('.app-shell').inert")
                assert c.evaluate("document.documentElement.scrollWidth<=innerWidth")
                report["screenshots"].append(c.screenshot("reviews-mobile.png"))
                report["checks"].append("375px: no page overflow, reduced motion, mobile nav focus/inert handling, review filters")
                c.call("Emulation.setDeviceMetricsOverride", {"width": 768, "height": 1024, "deviceScaleFactor": 1, "mobile": False})
                c.navigate("#quality?split=Train")
                assert c.evaluate("document.documentElement.scrollWidth<=innerWidth")
                report["screenshots"].append(c.screenshot("quality-tablet.png"))
                assert not c.errors, c.errors
                report["checks"].append("768px quality layout; no uncaught JavaScript/console errors during flow")
                report["runtime_errors"] = c.errors
                report["status"] = "PASSED"
                c.call("Browser.close", browser=True)
        except Exception as exc:
            report["error"] = str(exc)
            raise
        finally:
            if process and process.poll() is None:
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.terminate(); process.wait(timeout=5)
            stderr.close()
            report["browser_exit_code"] = process.returncode if process else None
            report["browser_log_tail"] = (Path(temporary) / "chrome.log").read_text(encoding="utf-8", errors="replace")[-5000:]
            report_path = ROOT / "reports" / "dashboard_browser_validation.json"
            report_path.parent.mkdir(exist_ok=True)
            report_path.write_bytes((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
