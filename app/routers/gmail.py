"""The local Gmail OAuth redirect and workspace controls."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.dependencies import db_path
from app.gmail import GmailError

PREFIX = "/integrations/gmail"
router = APIRouter(prefix=PREFIX, tags=["gmail"])

# The redirect from Google cannot carry the app's SameSite=Strict cookie.
# Completing it on this same-origin page retains the app's existing sign-in requirement.
CALLBACK_PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<title>Connecting Gmail</title>
<p id="message">Finishing Gmail sign-in…</p>
<a href="/ui/#/profile">Back to Profile</a>
<script>
const query = new URLSearchParams(location.search);
history.replaceState(null, "", location.pathname);
(async () => {
  try {
    const response = await fetch('/integrations/gmail/complete', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({state: query.get('state') || '', code: query.get('code')})
    });
    if (response.ok) {
      location.replace('/ui/#/profile');
      return;
    }
    const failure = await response.json();
    document.getElementById('message').textContent = typeof failure.detail === 'string'
      ? failure.detail : 'Gmail sign-in could not be completed. Try again from Profile.';
  } catch {
    document.getElementById('message').textContent = 'Gmail sign-in could not be completed. Try again from Profile.';
  }
})();
</script></html>"""


def _callback_uri(request: Request) -> str:
    if (request.client is None or request.client.host not in {"127.0.0.1", "::1"}
            or request.url.hostname != "127.0.0.1" or request.url.scheme != "http"):
        raise HTTPException(403, "Open the app at http://127.0.0.1 to connect Gmail.")
    origin = f"http://{request.url.netloc}"
    if request.method != "GET" and request.headers.get("origin") != origin:
        raise HTTPException(403, "Use the Profile page to manage Gmail.")
    return f"{origin}{PREFIX}/callback"


class ConsentResult(BaseModel):
    state: str = Field(max_length=128)
    code: str | None = Field(default=None, max_length=4096)


@router.get("/callback", include_in_schema=False)
def callback(request: Request):
    _callback_uri(request)
    return HTMLResponse(CALLBACK_PAGE, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
    })


@router.get("")
def status(request: Request):
    return request.app.state.gmail.status(db_path(request))


@router.post("/connect")
def connect(request: Request):
    redirect = _callback_uri(request)
    try:
        return {"authorization_url": request.app.state.gmail.start(db_path(request), redirect)}
    except GmailError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/complete", include_in_schema=False)
def complete(request: Request, body: ConsentResult):
    redirect = _callback_uri(request)
    try:
        request.app.state.gmail.finish(db_path(request), redirect, body.state, body.code)
    except GmailError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"connected": True}


@router.post("/check")
def check(request: Request):
    _callback_uri(request)
    try:
        return request.app.state.gmail.check(db_path(request))
    except GmailError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/disconnect")
def disconnect(request: Request):
    _callback_uri(request)
    request.app.state.gmail.disconnect(db_path(request))
    return {"connected": False}
