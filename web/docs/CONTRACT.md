# Time To Ready — Implementation Contract (BINDING)

Every file in this project is written against this document. If your code and
this document disagree, this document wins. Do not invent new event names,
route paths, JSON keys, CSS variables or DOM ids that are not listed here.

Already written and NOT to be modified (import and use them as-is):
`config.py`, `extensions.py`, `models.py`, `requirements.txt`, `.env.example`.

Stack: Flask 3.1.3, Flask-SocketIO 5.6.1 (`async_mode="gevent"`),
Flask-SQLAlchemy 3.1.1, Flask-Login 0.6.3, Flask-Limiter 4.1.1,
Flask-WTF 1.3.0 (CSRF), Pillow 12.3.0, Python 3.14.7.

---

## 1. Hard product rules

1. **Exactly two users.** Seeded from env at boot. No signup route, ever. A
   login attempt for any other username fails identically to a wrong password.
2. **Refresh forces re-login.** `GET /chat` may render successfully only once
   per login session (`Config.STRICT_REAUTH_ON_REFRESH`). A second render
   revokes the session and redirects to `/login`. Duplicate requests inside
   `Config.REFRESH_GRACE_SECONDS` do not count.
3. **No client-side persistence of chat.** Never use `localStorage`,
   `sessionStorage`, IndexedDB or cookies for messages, media or auth state.
   Settings live in the database, not the browser.
4. **Logout wipes the conversation** when `Config.WIPE_ON_LOGOUT` is true: all
   `Message` rows deleted and every file under `uploads/` unlinked. The peer is
   told over Socket.IO and their view empties live.
5. **Login notification** sends the literal string `Config.NOTIFICATION_TEXT`
   ("Someone logged in.") and nothing else. No username, IP, device, UA,
   location or timestamp in the body. Runs off the request thread; a provider
   failure must never block or fail a login.
6. `NOTIFICATION_PHONE` and all provider credentials are backend-only. They
   must never appear in a template, a JS file, or any JSON response.

---

## 2. HTTP routes

Blueprints: `auth` (auth.py), `main` (routes.py).

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/` | – | → `/chat` if authed else `/login` |
| GET | `/login` | – | renders `login.html`; if already authed → `/chat` |
| POST | `/login` | – | CSRF + rate limit `Config.LOGIN_RATELIMIT` |
| POST | `/logout` | yes | CSRF; wipes if configured; → `/login` |
| GET | `/chat` | yes | one-shot page-token gate; renders `chat.html` |
| GET | `/api/bootstrap` | yes | same payload as the `bootstrap` socket event |
| POST | `/api/upload` | yes | `multipart/form-data`, field name `image` |
| GET | `/media/<path:filename>` | yes | serves `uploads/`; `X-Content-Type-Options: nosniff` |
| POST | `/api/settings` | yes | JSON patch of settings |
| POST | `/api/chat/clear` | yes | delete all messages + media |
| GET | `/api/ice` | yes | WebRTC ICE server list |
| GET | `/healthz` | – | `{"ok": true}`, no auth, no secrets |

**Auth failure behaviour:** HTML requests redirect to `/login`; requests whose
path starts with `/api/` return `401 {"error": "unauthorized"}`.

### Request/response shapes

`POST /login` — form fields `username`, `password`, `csrf_token`.
Failure re-renders `login.html` with a generic error: *"Incorrect username or
password."* Never reveal which field was wrong.

`POST /api/upload` → `200 {"ok": true, "message": <Message dict>}`
Errors → `4xx {"ok": false, "error": "<human readable>"}`.
Validation order: size (`MAX_CONTENT_LENGTH`) → extension → Pillow
`Image.open().verify()` → format in `ALLOWED_IMAGE_FORMATS` → re-encode.
Re-encoding is mandatory: it strips EXIF/GPS and neutralises polyglot files.
Downscale so the longest edge ≤ `MAX_IMAGE_DIMENSION`. Filenames are
`secrets.token_urlsafe(16)` + canonical extension — never trust the client name.

`POST /api/settings` accepts any subset of:
`{"wallpaper","text_color","notifications_enabled","muted","show_online_status"}`
Values must be validated against the allow-lists in §5. Unknown key → 400.
Response: `{"ok": true, "settings": {...}}`.

`GET /api/ice` → `{"iceServers":[{"urls":[...]}, {"urls":[...],"username":...,"credential":...}]}`
Built from `Config.STUN_URLS` / `TURN_*`. Omit the TURN entry entirely when
`TURN_URLS` is empty.

---

## 3. Socket.IO contract

Namespace: default `/`. Both users join room `"chat"`; each user also joins a
private room `f"user:{user.id}"`.

**Connect handshake.** The client connects with
`io({ auth: { token: <socket_token> } })`. The server resolves the token to a
live, non-revoked `LoginSession`. On failure it raises
`ConnectionRefusedError("unauthorized")`. The socket token is rendered into
`chat.html` and held only in a JS variable — never stored.

### Client → server

| Event | Payload | Behaviour |
|---|---|---|
| `chat:send` | `{body, client_id}` | validate non-empty, ≤ `MAX_MESSAGE_LENGTH`; persist; echo `chat:message` to sender (with `client_id`) and peer |
| `chat:typing` | `{typing: bool}` | relay to peer only; never persisted |
| `chat:delivered` | `{ids: [int]}` | stamp `delivered_at` for peer-authored msgs; emit `chat:status` to author |
| `chat:seen` | `{up_to_id: int}` | stamp `seen_at` on all peer-authored msgs `id <= up_to_id`; emit `chat:seen_bulk` to author |
| `chat:delete` | `{id}` | only the author may delete; soft-delete + unlink media; broadcast `chat:deleted` |
| `chat:react` | `{id, emoji}` | emoji must be in the §5 allow-list; `null` clears; broadcast `chat:reaction` |
| `chat:clear` | `{}` | same as `POST /api/chat/clear`; broadcast `chat:cleared` |
| `call:invite` | `{mode: "audio"\|"video"}` | reject with `call:busy` if a call is active; creates `call_id`; → peer `call:incoming` |
| `call:accept` | `{call_id}` | → caller `call:accepted` |
| `call:reject` | `{call_id}` | → caller `call:rejected {reason:"declined"}` |
| `call:end` | `{call_id}` | → both `call:ended {reason, duration}` |
| `call:offer` | `{call_id, sdp}` | relay verbatim to peer |
| `call:answer` | `{call_id, sdp}` | relay verbatim to peer |
| `call:ice` | `{call_id, candidate}` | relay verbatim to peer |
| `call:media_state` | `{call_id, mic, cam}` | relay to peer |

### Server → client

| Event | Payload |
|---|---|
| `bootstrap` | `{me, peer, messages: [Message], settings, wallpapers, text_colors, max_image_mb}` |
| `chat:message` | `{message: Message}` |
| `chat:status` | `{id, status}` |
| `chat:seen_bulk` | `{ids: [int], at}` |
| `chat:typing` | `{typing: bool}` |
| `chat:deleted` | `{id}` |
| `chat:cleared` | `{by_display_name}` |
| `chat:reaction` | `{id, reaction, by_id}` |
| `presence:update` | `{user_id, online, last_seen, status_hidden}` |
| `call:incoming` | `{call_id, mode, from: {id, display_name, avatar_seed}}` |
| `call:accepted` | `{call_id}` |
| `call:rejected` | `{call_id, reason}` |
| `call:ended` | `{call_id, reason, duration}` |
| `call:busy` | `{call_id}` |
| `call:offer` / `call:answer` / `call:ice` | relayed verbatim |
| `call:media_state` | `{mic, cam}` |
| `session:revoked` | `{reason}` — client must hard-redirect to `/login` |

**Presence.** On connect set `is_online=True` and broadcast. On disconnect,
only clear presence if the user has no remaining connected sockets (track a
per-user socket-id set), then set `last_seen=utcnow()` and broadcast.

**`Message`** is exactly `models.Message.to_dict()`. Do not add or rename keys.

**Call state** lives in a module-level dict in `realtime.py`
(`{call_id: {"mode","caller_id","callee_id","state","started_at"}}`) — one
process, one active call, no DB row needed. States: `ringing → connected → ended`.

---

## 4. Design system

Dark, romantic, glassmorphic. Black base, pink/red gradient accents, pink neon
glow, rounded corners, soft shadows, smooth motion. Mobile-first.

`static/css/style.css` must define exactly these tokens on `:root`:

```css
--bg-0:#07050a; --bg-1:#0d0910; --bg-2:#141018; --bg-3:#1b1520;
--glass:rgba(255,255,255,.045); --glass-2:rgba(255,255,255,.07);
--glass-border:rgba(255,255,255,.09);
--accent:#ff2d6f; --accent-2:#ff5e8a; --accent-3:#c9184a;
--accent-soft:rgba(255,45,111,.14);
--grad-mine:linear-gradient(135deg,var(--accent-2),var(--accent-3));
--grad-brand:linear-gradient(135deg,#ff2d6f,#ff8fab);
--txt-0:#f7f2f5; --txt-1:#b9adb6; --txt-2:#7d7480;
--ok:#2ee6a8; --warn:#ffb703; --danger:#ff4d5e; --offline:#6b6b75;
--r-xl:26px; --r-lg:20px; --r-md:14px; --r-sm:9px;
--shadow-1:0 4px 24px rgba(0,0,0,.45);
--shadow-glow:0 0 24px rgba(255,45,111,.32);
--sidebar-w:300px; --rightbar-w:300px; --header-h:72px;
--ease:cubic-bezier(.22,1,.36,1);
```

`--accent` is overwritten at runtime by the user's text-colour choice, so all
accent usage must reference the variable rather than hard-coding `#ff2d6f`.

Breakpoints: `>1100px` three columns · `768–1100px` two columns (right rail
becomes a slide-over) · `<768px` single-column mobile chat.
Respect `@media (prefers-reduced-motion: reduce)`. Touch targets ≥ 44px.
Use `100dvh` (not `100vh`) for full-height layout so mobile browser chrome
does not clip the composer.

### Wallpapers (§5 ids)
Pure CSS — gradients plus inline SVG `data:` URI patterns. No binary assets.
Applied as `data-wallpaper="<id>"` on `#chat-scroll`.

### Text colours
`data-accent="<id>"` on `<html>` overrides `--accent`/`--accent-2`/`--accent-3`.

---

## 5. Allow-lists (must match exactly in Python and JS)

```
WALLPAPERS = hearts | love | dark-red | pink | black | romantic-sunset | minimal-dark | romantic-dark
TEXT_COLORS = pink | red | purple | blue | white | green
REACTIONS   = ❤️ | 😍 | 😂 | 😮 | 😢 | 👍
```
`romantic-dark` is the default wallpaper; `pink` the default text colour.

---

## 6. DOM id contract

`login.html`: `#login-form` `#username` `#password` `#login-error` `#login-btn`

`chat.html`:
- Shell: `#app` `#sidebar` `#center` `#rightbar` `#mobile-overlay`
- Header: `#peer-name` `#peer-avatar` `#peer-status` `#peer-dot`
  `#btn-audio-call` `#btn-video-call` `#btn-more` `#btn-back`
- Messages: `#chat-scroll` `#message-list` `#typing-indicator` `#empty-state`
- Composer: `#composer` `#msg-input` `#btn-send` `#btn-attach` `#file-input`
  `#btn-emoji` `#emoji-picker` `#btn-color` `#color-picker`
- Upload preview: `#upload-preview` `#preview-img` `#preview-send`
  `#preview-cancel` `#upload-progress` `#upload-bar`
- Settings: `#settings-panel` `#wallpaper-grid` `#color-grid`
  `#toggle-notifications` `#toggle-mute` `#toggle-online` `#btn-delete-chat`
  `#btn-logout`
- Call UI: `#call-overlay` `#call-state` `#call-timer` `#local-video`
  `#remote-video` `#btn-mic` `#btn-cam` `#btn-hangup` `#btn-fullscreen`
  `#incoming-call` `#btn-accept` `#btn-reject` `#incoming-name` `#incoming-mode`
- Misc: `#toast-host` `#confirm-dialog` `#confirm-text` `#confirm-ok`
  `#confirm-cancel`
- Bootstrap data: `<body data-socket-token="…" data-user-id="…" data-csrf="…">`

---

## 7. Security requirements

- CSRF on every state-changing HTTP request. AJAX sends
  `X-CSRFToken: <body data-csrf>`. Socket.IO is authorised by `socket_token`.
- Response headers on every response: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy` allowing only `camera=(self), microphone=(self)`,
  `Cross-Origin-Opener-Policy: same-origin`, plus HSTS when `FORCE_HTTPS`.
- **CSP:** `default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:;
  script-src 'self'; style-src 'self'; connect-src 'self' ws: wss:;
  frame-ancestors 'none'; base-uri 'none'; object-src 'none'`.
  Consequence: **no inline `<script>` and no inline `onclick=`.** All JS lives
  in `static/js/*.js`. Socket.IO client is vendored to
  `static/js/vendor/socket.io.min.js` — no CDN.
- Escape all user content. Build message DOM with `textContent`, never
  `innerHTML`, for anything user-supplied.
- `/media/<filename>` must reject traversal: validate the name against
  `^[A-Za-z0-9_-]{8,64}\.(jpg|jpeg|png|gif|webp)$` and serve via
  `send_from_directory`.
- Never log passwords, tokens, or notification credentials.

---

## 8. File ownership (one owner per file — do not touch another agent's files)

| File | Contents |
|---|---|
| `app.py` | app factory, blueprint + extension registration, security headers, seeding, error handlers, CLI, `run.py` entry |
| `auth.py` | `auth` blueprint: login/logout, one-shot page gate, rate limit, session lifecycle |
| `routes.py` | `main` blueprint: `/chat`, `/api/bootstrap`, upload, `/media`, settings, clear, `/api/ice`, `/healthz` |
| `realtime.py` | every Socket.IO handler: chat, presence, WebRTC signalling |
| `notifications.py` | provider-agnostic login notifier (twilio/log/disabled) |
| `services.py` | shared helpers: wipe_conversation(), image processing, allow-lists, bootstrap payload |
| `templates/login.html` | login page |
| `templates/chat.html` | chat shell (all panels/overlays per §6) |
| `static/css/style.css` | complete design system |
| `static/js/auth.js` | login page behaviour |
| `static/js/chat.js` | socket wiring, messages, typing, receipts, upload, settings |
| `static/js/call.js` | WebRTC audio/video |
| `static/js/ui.js` | toasts, confirm dialog, emoji picker, panel toggles |
| `tests/` | pytest suite |
| `README.md` | setup + deployment |
