from base64 import b64decode
from binascii import Error as Base64Error
from datetime import timezone
import hashlib
from hmac import compare_digest, digest as hmac_digest
from html import escape
import logging
import secrets
from urllib.parse import parse_qs

from fastapi import Request
from fastapi.responses import HTMLResponse
from pymongo.errors import DuplicateKeyError, PyMongoError
from starlette.requests import ClientDisconnect


LOGGER = logging.getLogger(__name__)
ADMIN_ROUTE = "/admin/boxes"
PAGE_SIZE = 50
METADATA_FIELDS = {
    "customer": "Customer / organization",
    "brand": "Box brand",
    "model": "Box model",
    "asset_tag": "Asset tag",
}
METADATA_MAX_CHARS = 100
MEMO_MAX_CHARS = 4000
# The browser can percent-encode each UTF-8 byte of the metadata and memo.
FORM_MAX_BYTES = 64 * 1024
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
}


def html_page(title, body, status=200, headers=None):
    return HTMLResponse(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · ClawBox</title>
<style>
  :root {{ color-scheme: light; font: 16px/1.55 system-ui, sans-serif; color: #172638; background: #f3f6fa; }}
  main {{ max-width: 50rem; margin: 4rem auto; padding: clamp(1rem, 5vw, 3rem); background: #fff;
           border: 1px solid #d7e0eb; border-radius: 1rem; }}
  body {{ margin: 1rem; }}
  h1 {{ line-height: 1.1; margin: 0 0 .8rem; }}
  h2 {{ margin-top: 2rem; }}
  table {{ width: 100%; border-collapse: collapse; text-align: left; }}
  td, th {{ padding: .7rem .5rem; border-bottom: 1px solid #d7e0eb; }}
  td {{ vertical-align: top; overflow-wrap: anywhere; }}
  code {{ overflow-wrap: anywhere; }}
  .fields {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
             gap: .8rem 1rem; margin: 1rem 0; min-width: 0; }}
  label {{ display: grid; gap: .25rem; font-weight: 600; }}
  input, textarea {{ box-sizing: border-box; min-width: 0; width: 100%; border: 1px solid #8c9caf;
                     border-radius: .4rem; padding: .45rem .6rem; font: inherit; }}
  .memo-field {{ grid-column: 1 / -1; }}
  textarea {{ resize: vertical; }}
  .memo-text {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
  summary {{ cursor: pointer; }}
  button {{ background: #124c91; color: #fff; border: 0; border-radius: .5rem; padding: .7rem 1rem;
            font: inherit; font-weight: 650; cursor: pointer; }}
  a {{ color: #124c91; }}
  nav {{ display: flex; flex-wrap: wrap; gap: 1rem; margin-top: 1rem; }}
  dt {{ font-weight: 650; margin-top: .8rem; }}
  dd {{ margin-inline-start: 0; padding: .5rem; background: #f3f6fa; border-radius: .4rem; }}
</style>
</head>
<body><main><h1>{title}</h1>{body}</main></body></html>""",
        status_code=status, headers={**PAGE_HEADERS, **(headers or {})})


def authorized(request, password):
    authorization = request.headers.getlist("authorization")
    if len(authorization) != 1:
        return False
    scheme, _, value = authorization[0].partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        credentials = b64decode(value, validate=True)
    except (Base64Error, ValueError):
        return False
    return compare_digest(credentials, b"admin:" + password)


def csrf_token(password):
    return hmac_digest(password, b"diagnostics-admin-register-box", "sha256").hex()


async def registration_metadata(request, password):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        return None
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > FORM_MAX_BYTES:
                return None
            body.extend(chunk)
        fields = parse_qs(body.decode("ascii"), strict_parsing=True, keep_blank_values=True,
                          errors="strict", max_num_fields=len(METADATA_FIELDS) + 2)
        submitted, = fields.pop("csrf", [""])
        submitted = submitted.encode("ascii")
    except (ValueError, ClientDisconnect):
        return None
    if not compare_digest(submitted, csrf_token(password).encode("ascii")):
        return None
    metadata = {}
    for key, values in fields.items():
        if (key not in METADATA_FIELDS and key != "memo") or len(values) != 1:
            raise ValueError("Invalid metadata field")
        value = values[0].strip()
        if not value:
            continue
        if key == "memo":
            value = value.replace("\r\n", "\n").replace("\r", "\n")
            if len(value) > MEMO_MAX_CHARS or any(not (char.isprintable() or char in "\n\t") for char in value):
                raise ValueError("Invalid memo")
        elif len(value) > METADATA_MAX_CHARS or not value.isprintable():
            raise ValueError("Invalid metadata value")
        metadata[key] = value
    return metadata


def registration_list(boxes, page, password):
    rows = []
    for box in boxes[:PAGE_SIZE]:
        created = box["created_at"].replace(tzinfo=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        metadata = box.get("metadata", {})
        details = "<br>".join(
            f"<strong>{label}</strong> {escape(metadata[key])}"
            for key, label in METADATA_FIELDS.items() if key in metadata
        )
        memo = metadata.get("memo", "")
        memo_cell = (f'<details><summary>View memo</summary><div class="memo-text">{escape(memo)}</div></details>'
                     if memo else "—")
        rows.append(f"<tr><td><code>{escape(box['_id'])}</code></td><td>{details or '—'}</td>"
                    f"<td>{memo_cell}</td><td>{created} UTC</td></tr>")
    if rows:
        table = ('<table><thead><tr><th scope="col">Serial number</th><th scope="col">Box details</th>'
                 '<th scope="col">Memo</th><th scope="col">Issued (UTC)'
                 '</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table>")
    else:
        table = "<p>No box credentials on this page.</p>"
    previous = f'<a href="{ADMIN_ROUTE}?page={page - 1}">Previous page</a>' if page > 1 else ""
    following = f'<a href="{ADMIN_ROUTE}?page={page + 1}">Next page</a>' if len(boxes) > PAGE_SIZE else ""
    fields = "".join(
        f'<label>{label}<input type="text" name="{key}" maxlength="{METADATA_MAX_CHARS}"></label>'
        for key, label in METADATA_FIELDS.items()
    )
    return html_page("Box provisioning", f"""
<p>Generate a serial number and log upload token for a new box.</p>
<form method="post" action="{ADMIN_ROUTE}">
  <input type="hidden" name="csrf" value="{csrf_token(password)}">
  <fieldset class="fields"><legend>Box details (optional)</legend>
    {fields}
    <label class="memo-field">Memo
      <textarea name="memo" rows="5" maxlength="{MEMO_MAX_CHARS}"></textarea>
    </label>
  </fieldset>
  <button type="submit">Generate box credentials</button>
</form>
<h2>Issued credentials</h2>
{table}
<nav aria-label="Registry pages">{previous}{following}</nav>
""")


async def issue_box(repository, credentials, metadata):
    reserved_serials = {identity.source_id for identity in credentials.values() if identity.source == "box"}
    for _attempt in range(5):
        serial = "BOX-" + secrets.token_hex(8).upper()
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("ascii")).digest()
        if serial in reserved_serials or digest in credentials:
            continue
        try:
            await repository.register_box(serial, digest, metadata)
        except DuplicateKeyError:
            continue
        return serial, token
    return None


def install_admin_routes(app):
    @app.api_route(ADMIN_ROUTE, methods=["GET", "POST"], include_in_schema=False)
    async def admin_boxes(request: Request):
        config = app.state.settings
        password = config.admin_password
        if password is None:
            return html_page("Page unavailable", "", 404)
        if not authorized(request, password):
            return html_page("Sign in to provision boxes", "", 401, {
                "WWW-Authenticate": 'Basic realm="ClawBox provisioning"',
            })
        repository = app.state.store
        try:
            if request.method == "GET":
                try:
                    page = int(request.query_params.get("page", "1"))
                    if not 1 <= page <= 1_000_000:
                        raise ValueError
                except ValueError:
                    return html_page("Invalid page number", "", 400)
                boxes = await repository.list_boxes((page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
                return registration_list(boxes, page, password)
            try:
                metadata = await registration_metadata(request, password)
            except ValueError:
                return html_page("Invalid box details", f"""
<p>Use up to {METADATA_MAX_CHARS} printable characters per field and up to {MEMO_MAX_CHARS} characters for the memo.</p>
<p><a href="{ADMIN_ROUTE}">Return to box provisioning</a> and try again.</p>
""", 400)
            if metadata is None:
                return html_page("Registration request rejected",
                                 f'<p><a href="{ADMIN_ROUTE}">Return to box provisioning</a> and try again.</p>', 403)
            issued = await issue_box(repository, config.credentials, metadata)
        except PyMongoError:
            LOGGER.warning("MongoDB could not complete a box registry operation")
            issued = None
        if issued is None:
            return html_page("Box registry unavailable",
                             f'<p><a href="{ADMIN_ROUTE}">Return to box provisioning</a> and try again.</p>', 503)
        serial, token = issued
        return html_page("Box credentials issued", f"""
<p>Copy the serial and token into the box setup command. This page shows the token once.</p>
<dl><dt>Serial number</dt><dd><code>{escape(serial)}</code></dd>
<dt>Log upload token</dt><dd><code>{escape(token)}</code></dd></dl>
<p><a href="{ADMIN_ROUTE}">Return to box provisioning</a></p>
""", 201)
