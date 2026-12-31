"""Browser smoke test of the production UI. Run after `npm run build` with Playwright installed.

A disposable browser profile and stubbed backend prevent real captures, voice, and task changes.
"""

import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright


class Assets(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def run(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(4000)
    page.add_init_script("""
      window.pending = [];
      window.gate = id => ({id, preview:[], payload:{}, action:'fs_write', description:'Save file', risk:'MEDIUM', status:'PENDING'});
      window.fetch = async (url) => String(url).endsWith('/approvals')
        ? new Response(JSON.stringify(window.pending), {headers: {'Content-Type': 'application/json'}})
        : new Response('{}', {status: 503});
      navigator.mediaDevices.getUserMedia = async () => {
        const ctx = new AudioContext();
        const stream = ctx.createMediaStreamDestination().stream;
        window.mic = stream.getAudioTracks()[0];
        return stream;
      };
      window.WebSocket = class {
        static CONNECTING = 0; static OPEN = 1;
        constructor() { this.readyState = 1; window.dotSocket = this; }
        close() { this.readyState = 3; }
        send() {}
      };
    """)
    page.goto(url)
    page.get_by_text("Floating dot", exact=True).click()
    dot = page.locator(".companion-button")
    wheel = page.locator(".companion-wheel")
    expect(dot).to_be_visible()
    dot.click()
    expect(wheel).to_be_focused()
    # A global hover transform used to rotate the Voice sector on top of Chat.
    for name in ["chat", "snip", "voice", "tasks", "approvals", "settings"]:
        item = page.locator(f"[data-action={name}] .companion-caption")
        item.hover()
        assert (
            item.evaluate("""element => {
            const b = element.getBoundingClientRect();
            return document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2)
              .closest('button').dataset.action;
        }""")
            == name
        )
    page.keyboard.press("ArrowRight")
    expect(page.locator("[data-action=chat]")).to_be_focused()
    page.keyboard.press("Escape")
    expect(dot).to_be_focused()
    dot.dblclick()
    expect(wheel).to_have_count(0)
    panel = page.locator(".companion-panel")
    panel.get_by_text("Find next steps").click()
    expect(panel.locator("textarea")).to_have_value(
        "Find the next steps, owners and deadlines in these notes: "
    )
    page.keyboard.press("Escape")
    expect(panel).to_have_count(0)
    dot.press("Enter")
    expect(wheel).to_be_focused()
    page.keyboard.press("v")
    expect(dot.locator(".companion-wave")).to_be_visible()
    panel.get_by_text("Mute", exact=True).click()
    expect(dot.locator(".companion-wave")).to_have_count(0)
    assert not page.evaluate("window.mic.enabled")
    panel.get_by_text("Unmute", exact=True).click()
    expect(dot.locator(".companion-wave")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dot.locator(".companion-wave")).to_have_count(0)
    assert page.evaluate("window.mic.readyState === 'ended'")
    page.keyboard.press("Escape")
    expect(panel).to_have_count(0)
    dot.hover()
    page.mouse.down()
    page.mouse.move(42, 42, steps=12)
    page.mouse.up()
    page.wait_for_timeout(400)
    assert dot.bounding_box()["x"] < 40
    expect(wheel).to_have_count(0)
    dot.press("Enter")
    expect(wheel).to_be_focused()
    box = wheel.bounding_box()
    assert box["x"] >= 0 and box["y"] >= 0
    page.keyboard.press("s")
    expect(page.get_by_text("Drag to select a region", exact=False)).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    dot.click(button="right")
    expect(
        page.get_by_text("Track work, review approvals and inspect what changed.")
    ).to_be_visible()
    page.reload()
    expect(dot).to_be_visible()
    assert dot.bounding_box()["x"] < 40
    page.evaluate("""() => {
      window.pending = [gate('first'), gate('second')];
      window.dotSocket.onmessage({data:JSON.stringify({type:'approval_required',sequence:1,data:{},message:'Review'})});
    }""")
    expect(dot.locator(".companion-count")).to_have_text("2")
    expect(dot.locator(".companion-offline")).to_be_visible()
    page.evaluate("""() => {
      window.pending = [gate('second')];
      window.dotSocket.onmessage({data:JSON.stringify({type:'approval_resolved',sequence:2,data:{approval_id:'first'}})});
    }""")
    expect(dot.locator(".companion-count")).to_have_text("1")
    assert not errors, errors


def menu_lifecycle(page, url):
    """Simulate Tauri's persistent hidden menu and targeted open events, not the OS."""
    page.clock.install()
    page.add_init_script("""
      window.fetch = async () => new Response('[]', {status: 200});
      window.WebSocket = class { static CONNECTING=0; static OPEN=1; close() {} };
      const handlers = [], events = {};
      window.commands = [];
      window.__TAURI_INTERNALS__ = {
        metadata: {currentWindow: {label:'menu'}},
        transformCallback(fn) { return handlers.push(fn)-1; },
        async invoke(cmd, args) {
          if(cmd === 'plugin:event|listen') {
            events[args.event] = args;
            return args.handler;
          }
          commands.push({cmd,args});
          return null;
        }
      };
      window.openWheel = () => {
        const e = events['dobot://menu-opened'];
        if (e.target.label !== 'menu') throw new Error('listener was not targeted');
        handlers[e.handler]({payload:null});
      };
    """)
    page.goto(url)
    page.wait_for_function("window.commands.length > 0")
    for _ in range(2):
        page.evaluate("commands.length = 0; openWheel()")
        expect(page.locator(".companion-wheel")).to_be_focused()
        page.clock.fast_forward(10000)
        page.keyboard.press("ArrowRight")
        page.clock.fast_forward(6000)
        assert not page.evaluate("commands.some(c=>c.cmd==='close_menu')")
        page.clock.fast_forward(10000)
        assert page.evaluate("commands.filter(c=>c.cmd==='close_menu').length") == 1
    page.evaluate("openWheel()")
    expect(page.locator(".companion-wheel")).to_be_focused()
    page.keyboard.press("a")
    page.wait_for_function(
        "commands.some(c=>c.cmd==='open_dashboard' && c.args.route==='approvals')"
    )


if __name__ == "__main__":
    dist = Path(__file__).resolve().parents[1] / "dist"
    if not (dist / "index.html").exists():
        raise SystemExit("Run npm run build first")
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Assets, directory=str(dist))
    ) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM_PATH")
                )
                try:
                    for width in (1180, 390):
                        page = browser.new_page(
                            viewport={"width": width, "height": 740},
                            reduced_motion="reduce",
                        )
                        run(page, f"http://127.0.0.1:{server.server_port}/")
                        page.close()
                        print(f"PASS: dot at {width}px")
                    page = browser.new_page(viewport={"width": 310, "height": 310})
                    page.set_default_timeout(4000)
                    menu_lifecycle(page, f"http://127.0.0.1:{server.server_port}/")
                    print(
                        "PASS: targeted menu reopen, inactivity reset and approval routing"
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
