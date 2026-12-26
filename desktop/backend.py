"""Firebase wallet backend for the desktop app (talks to Firebase over its REST API)."""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import fbconfig

AUTH = "https://identitytoolkit.googleapis.com/v1/accounts"
TOKEN_URL = "https://securetoken.googleapis.com/v1/token"
FS = f"https://firestore.googleapis.com/v1/projects/{fbconfig.PROJECT_ID}/databases/(default)/documents"
FS_NAME = f"projects/{fbconfig.PROJECT_ID}/databases/(default)/documents"
AUTH_FILE = os.path.join(os.path.expanduser("~"), ".pdfmergerpro_auth.json")

FRIENDLY = {
    "EMAIL_NOT_FOUND": "No account found with this email.",
    "INVALID_PASSWORD": "Wrong password.",
    "INVALID_LOGIN_CREDENTIALS": "Wrong email or password.",
    "EMAIL_EXISTS": "An account with this email already exists.",
    "WEAK_PASSWORD": "Password must be at least 6 characters.",
    "INVALID_EMAIL": "Please enter a valid email address.",
    "MISSING_PASSWORD": "Please enter your password.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Please try again later.",
    "USER_DISABLED": "This account has been disabled.",
    "TOKEN_EXPIRED": "Your session expired. Please log in again.",
    "INVALID_REFRESH_TOKEN": "Your session expired. Please log in again.",
}


class ApiError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def configured():
    k = fbconfig.API_KEY or ""
    return bool(k) and not k.startswith("PASTE")


def _friendly(msg):
    for k, v in FRIENDLY.items():
        if msg.startswith(k):
            return v
    return msg


def _request(method, url, body=None, token=None, form=False, timeout=30):
    data, headers = None, {}
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            msg = json.loads(raw)["error"]["message"]
        except Exception:
            msg = raw[:200] or str(e)
        raise ApiError(_friendly(msg), e.code)
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ApiError("No internet connection. Please check your network and try again.")


def _s(v):
    return {"stringValue": str(v)}


def _i(v):
    return {"integerValue": str(int(v))}


def _get(fields, key, default=""):
    v = fields.get(key)
    if not v:
        return default
    if "stringValue" in v:
        return v["stringValue"]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "booleanValue" in v:
        return v["booleanValue"]
    return default


class Session:
    def __init__(self):
        self.uid = ""
        self.email = ""
        self.id_token = ""
        self.refresh_token = ""
        self.exp = 0.0

    # ---------- auth ----------
    def _apply(self, d):
        self.id_token = d.get("idToken") or d.get("id_token") or self.id_token
        self.refresh_token = d.get("refreshToken") or d.get("refresh_token") or self.refresh_token
        self.uid = d.get("localId") or d.get("user_id") or self.uid
        self.email = d.get("email") or self.email
        self.exp = time.time() + int(d.get("expiresIn") or d.get("expires_in") or 3600)

    def _save(self):
        try:
            with open(AUTH_FILE, "w", encoding="utf-8") as f:
                json.dump({"refreshToken": self.refresh_token, "email": self.email}, f)
        except Exception:
            pass

    def sign_in(self, email, password):
        d = _request("POST", f"{AUTH}:signInWithPassword?key={fbconfig.API_KEY}",
                     {"email": email.strip(), "password": password, "returnSecureToken": True})
        self._apply(d)
        self._save()

    def sign_up(self, email, password):
        d = _request("POST", f"{AUTH}:signUp?key={fbconfig.API_KEY}",
                     {"email": email.strip(), "password": password, "returnSecureToken": True})
        self._apply(d)
        _request("PATCH", f"{FS}/users/{self.uid}",
                 {"fields": {"email": _s(self.email), "balance": _i(0)}}, self.id_token)
        self._save()

    def reset_password(self, email):
        _request("POST", f"{AUTH}:sendOobCode?key={fbconfig.API_KEY}",
                 {"requestType": "PASSWORD_RESET", "email": email.strip()})

    def try_resume(self):
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.refresh_token = saved.get("refreshToken", "")
            self.email = saved.get("email", "")
            if not self.refresh_token:
                return False
            self._refresh()
            return True
        except Exception:
            self.sign_out()
            return False

    def _refresh(self):
        d = _request("POST", f"{TOKEN_URL}?key={fbconfig.API_KEY}",
                     {"grant_type": "refresh_token", "refresh_token": self.refresh_token}, form=True)
        self._apply(d)
        self._save()

    def sign_out(self):
        self.uid = self.email = self.id_token = self.refresh_token = ""
        self.exp = 0.0
        try:
            os.remove(AUTH_FILE)
        except OSError:
            pass

    def token(self):
        if not self.refresh_token:
            raise ApiError("Please log in again.")
        if time.time() > self.exp - 60:
            self._refresh()
        return self.id_token

    # ---------- wallet ----------
    def balance(self):
        try:
            d = _request("GET", f"{FS}/users/{self.uid}", token=self.token())
        except ApiError as e:
            if e.status == 404:
                return 0
            raise
        return int(_get(d.get("fields", {}), "balance", 0))

    def charge(self, note="Merge PDF"):
        """Deduct Rs 1 and write a history entry, atomically."""
        tok = self.token()
        tx = _request("POST", f"{FS}:beginTransaction", {"options": {"readWrite": {}}}, tok)["transaction"]
        try:
            d = _request("GET", f"{FS}/users/{self.uid}?transaction={urllib.parse.quote(tx, safe='')}", token=tok)
            cur = int(_get(d.get("fields", {}), "balance", 0))
        except ApiError as e:
            if e.status != 404:
                raise
            cur = 0
        if cur < 1:
            raise ApiError("Insufficient balance. Please recharge your wallet first.")
        uname = f"{FS_NAME}/users/{self.uid}"
        writes = [
            {"update": {"name": uname, "fields": {"balance": _i(cur - 1)}},
             "updateMask": {"fieldPaths": ["balance"]}},
            {"update": {"name": f"{uname}/history/{uuid.uuid4().hex[:20]}",
                        "fields": {"type": _s("debit"), "amount": _i(-1), "note": _s(note),
                                   "createdAt": _i(time.time() * 1000)}},
             "currentDocument": {"exists": False}},
        ]
        _request("POST", f"{FS}:commit", {"writes": writes, "transaction": tx}, tok)

    def request_topup(self, amount, utr):
        _request("POST", f"{FS}/topups", {"fields": {
            "uid": _s(self.uid), "email": _s(self.email), "amount": _i(amount),
            "utr": _s(utr), "status": _s("pending"), "createdAt": _i(time.time() * 1000)}}, self.token())

    def _query_docs(self, parent, query):
        url = f"{FS}/{parent}:runQuery" if parent else f"{FS}:runQuery"
        res = _request("POST", url, {"structuredQuery": query}, self.token())
        return [(r["document"]["name"].split("/")[-1], r["document"]["fields"]) for r in res if "document" in r]

    def _query(self, parent, query):
        return [f for _, f in self._query_docs(parent, query)]

    def history(self):
        docs = self._query(f"users/{self.uid}", {
            "from": [{"collectionId": "history"}],
            "orderBy": [{"field": {"fieldPath": "createdAt"}, "direction": "DESCENDING"}],
            "limit": 100})
        return [{"amount": _get(f, "amount", 0), "note": _get(f, "note"), "at": _get(f, "createdAt", 0)} for f in docs]

    def my_topups(self):
        docs = self._query("", {
            "from": [{"collectionId": "topups"}],
            "where": {"fieldFilter": {"field": {"fieldPath": "uid"}, "op": "EQUAL", "value": _s(self.uid)}}})
        rows = [{"amount": _get(f, "amount", 0), "utr": _get(f, "utr"), "status": _get(f, "status"),
                 "at": _get(f, "createdAt", 0)} for f in docs]
        return sorted(rows, key=lambda r: r["at"], reverse=True)[:10]

    # ---------- admin-managed info ----------
    def _config(self, name):
        try:
            return _request("GET", f"{FS}/config/{name}", token=self.token()).get("fields", {})
        except ApiError as e:
            if e.status == 404:
                return {}
            raise

    def notice(self):
        return _get(self._config("notice"), "text")

    def upi(self):
        return _get(self._config("payment"), "upi") or fbconfig.UPI_ID

    def support(self):
        f = self._config("support")
        return {"phone": _get(f, "phone"), "whatsapp": _get(f, "whatsapp"), "email": _get(f, "email")}

    # ---------- admin ----------
    def is_admin(self):
        return self.email.strip().lower() == fbconfig.ADMIN_EMAIL.strip().lower()

    def pending_topups(self):
        docs = self._query_docs("", {
            "from": [{"collectionId": "topups"}],
            "where": {"fieldFilter": {"field": {"fieldPath": "status"}, "op": "EQUAL", "value": _s("pending")}}})
        rows = [{"id": i, "uid": _get(f, "uid"), "email": _get(f, "email"), "amount": _get(f, "amount", 0),
                 "utr": _get(f, "utr"), "at": _get(f, "createdAt", 0)} for i, f in docs]
        return sorted(rows, key=lambda r: r["at"])

    def decide(self, row, approve):
        """Approve (credit the wallet + history entry) or reject a recharge request, atomically."""
        tok = self.token()
        tx = _request("POST", f"{FS}:beginTransaction", {"options": {"readWrite": {}}}, tok)["transaction"]
        q = urllib.parse.quote(tx, safe="")
        td = _request("GET", f"{FS}/topups/{row['id']}?transaction={q}", token=tok)
        if _get(td.get("fields", {}), "status") != "pending":
            raise ApiError("This request has already been processed.")
        writes = []
        if approve:
            uname = f"{FS_NAME}/users/{row['uid']}"
            try:
                ud = _request("GET", f"{FS}/users/{row['uid']}?transaction={q}", token=tok)
                cur = int(_get(ud.get("fields", {}), "balance", 0))
            except ApiError as e:
                if e.status != 404:
                    raise
                cur = 0
            writes.append({"update": {"name": uname, "fields": {"balance": _i(cur + int(row["amount"]))}},
                           "updateMask": {"fieldPaths": ["balance"]}})
            writes.append({"update": {"name": f"{uname}/history/{uuid.uuid4().hex[:20]}",
                                      "fields": {"type": _s("credit"), "amount": _i(row["amount"]),
                                                 "note": _s(f"UPI recharge (UTR {row['utr']})"),
                                                 "createdAt": _i(time.time() * 1000)}},
                           "currentDocument": {"exists": False}})
        writes.append({"update": {"name": f"{FS_NAME}/topups/{row['id']}",
                                  "fields": {"status": _s("approved" if approve else "rejected")}},
                       "updateMask": {"fieldPaths": ["status"]}})
        _request("POST", f"{FS}:commit", {"writes": writes, "transaction": tx}, tok)

    def set_upi(self, upi):
        _request("PATCH", f"{FS}/config/payment", {"fields": {"upi": _s(upi.strip())}}, self.token())

    def set_notice(self, text):
        _request("PATCH", f"{FS}/config/notice",
                 {"fields": {"text": _s(text.strip()), "updatedAt": _i(time.time() * 1000)}}, self.token())

    def set_support(self, phone, whatsapp, email):
        _request("PATCH", f"{FS}/config/support", {"fields": {
            "phone": _s(phone.strip()), "whatsapp": _s(whatsapp.strip()), "email": _s(email.strip())}}, self.token())

    # ---------- notifications ----------
    def check_events(self, seen):
        """Find new things worth a popup. `seen` is a dict that is updated in place (and should be saved).
        Admin -> new pending recharge requests. User -> recharge requests that were approved/rejected."""
        events = []
        if self.is_admin():
            rows = self.pending_topups()
            known = set(seen.get("admin", []))
            events = [{"type": "request", "row": r} for r in rows if r["id"] not in known]
            seen["admin"] = [r["id"] for r in rows]
        else:
            rows = [r for r in self.my_topups() if r["status"] != "pending"]
            keys = [f"{r['utr']}:{r['status']}" for r in rows]
            if "user" not in seen:  # first run: do not announce old requests
                seen["user"] = keys
            else:
                known = set(seen["user"])
                events = [{"type": "result", "row": r} for r, k in zip(rows, keys) if k not in known]
                seen["user"] = sorted(known | set(keys))
        return events

    # ---------- desktop update (set by admin) ----------
    def desktop_update(self):
        f = self._config("desktopUpdate")
        return {"version": int(_get(f, "version", 0) or 0), "url": _get(f, "url"),
                "mandatory": bool(_get(f, "mandatory", False)), "message": _get(f, "message")}

    def set_desktop_update(self, version, url, mandatory, message):
        _request("PATCH", f"{FS}/config/desktopUpdate", {"fields": {
            "version": _i(version), "url": _s(url.strip()),
            "mandatory": {"booleanValue": bool(mandatory)}, "message": _s(message.strip())}}, self.token())
