"""Keyword comment -> DM. Watches every posted item for 14 days whose caption has "Comment <KEYWORD>" (or id 'lead-<keyword>').
When a comment contains the keyword, sends one private reply (Instagram private replies API) with the
checklist link and a short public reply. Every handled comment is logged in dm_log.csv (never DMs twice).
Run:  python dm_keywords.py          (process)
      python dm_keywords.py --check  (print permission diagnostics only)"""
import os, sys, re, csv, json, random, datetime as dt
from common import api, read_queue

IG = os.environ.get("IG_USER_ID", "")
LINKS = json.load(open("checklist_links.json"))
NAMES = {"GST": "GST Registration Checklist", "ITR": "Income Tax Return Checklist", "ROC": "ROC Annual Compliance Checklist",
         "LOAN": "Business Loan Document Checklist", "SUBSIDY": "Subsidy Claim Checklist"}
DM = ("Hi! Here's your free {name}:\n{link}\n\n"
      "Any questions? Reply here or call/WhatsApp 7020570215.\n\n- Ruyan Corporate Services")
GENERIC = ("Hi! Thanks for commenting {kw} on our post. Our team will send you the details shortly.\n\n"
           "Reply here with your WhatsApp number, or message us directly on WhatsApp 7020570215.\n\n- Ruyan Corporate Services")
# Public comment replies (user 7 Nov: "Thanks for your interest. Kindly follow us and check your dm")
PUBLIC = ["Thanks for your interest! Kindly follow us and check your DM 📩",
          "Thank you for your interest! Please follow us and check your DM 📩",
          "Thanks for your interest! Do follow us and check your DM 📩"]
PUBLIC_NODM = "Thanks for your interest! Kindly follow us, and WhatsApp us on 7020570215 for the details."
# Per-keyword DM text approved by the user (dm_messages.json); falls back to checklist / GENERIC
CUSTOM = json.load(open("dm_messages.json")) if os.path.exists("dm_messages.json") else {}
LOG = "dm_log.csv"; FIELDS = ["comment_id", "media_id", "keyword", "username", "comment", "dm", "public", "at", "error"]
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

def page_token():
    """Private replies go through the linked Facebook Page. Find it and its token."""
    pid, ptok = os.environ.get("PAGE_ID"), os.environ.get("PAGE_ACCESS_TOKEN")
    if pid and ptok: return pid, ptok
    r = api("GET", "me/accounts", {"fields": "id,name,access_token,instagram_business_account"})
    for p in r.get("data", []):
        if (p.get("instagram_business_account") or {}).get("id") == IG: return p["id"], p["access_token"]
    raise RuntimeError("linked Facebook Page not found in me/accounts")

def private_reply(comment_id, text):
    pid, ptok = page_token(); saved = os.environ["IG_ACCESS_TOKEN"]
    try:
        os.environ["IG_ACCESS_TOKEN"] = ptok
        return api("POST", f"{pid}/messages", {"recipient": json.dumps({"comment_id": comment_id}), "message": json.dumps({"text": text})})
    finally:
        os.environ["IG_ACCESS_TOKEN"] = saved

def check():
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf): _check()
    out = buf.getvalue(); print(out); open("dm_check.txt", "w").write(out)

def _check():
    for path, params in (("me/permissions", {}), ("me/accounts", {"fields": "id,name,instagram_business_account,tasks"}),
                         (IG, {"fields": "username,followers_count"})):
        try:
            r = api("GET", path, params)
            if "data" in r: r = [{k: v for k, v in x.items() if k != "access_token"} for x in r["data"]]
            print(path, "->", json.dumps(r)[:1500])
        except Exception as e: print(path, "ERROR", e)
    try: print("page:", page_token()[0])
    except Exception as e: print("page ERROR", e)

def main():
    if "--check" in sys.argv: return check()
    done = {}
    if os.path.exists(LOG):
        for r in csv.DictReader(open(LOG, newline="", encoding="utf-8")): done[r["comment_id"]] = r
    me = api("GET", IG, {"fields": "username"}).get("username", "")
    now = dt.datetime.now(IST); new = []
    for row in read_queue():
        if row["status"] != "posted" or not row["posted_media_id"]: continue
        m = re.search(r"lead-([a-z]+)", row["id"]) or re.search(r"\bComment\s+([A-Z]{3,})\b", row.get("caption", ""))
        if not m: continue
        kw = m.group(1).upper()
        try:
            if now - dt.datetime.fromisoformat(row["posted_at"]) > dt.timedelta(days=14): continue
        except Exception: pass
        res = api("GET", f"{row['posted_media_id']}/comments", {"fields": "id,text,username,timestamp", "limit": "100"})
        try:
            cc = api("GET", row["posted_media_id"], {"fields": "comments_count"}).get("comments_count")
        except Exception as e: cc = f"err {str(e)[:120]}"
        print(f"watch {row['id']} kw={kw} comments_count={cc} api_returned={len(res.get('data', []))}",
              [(x.get("username", "?"), x.get("text", "")[:40]) for x in res.get("data", [])][:10])
        for c in res.get("data", []):
            if c["id"] in done or c.get("username") == me: continue
            if not re.search(rf"\b{kw}\b", c.get("text", ""), re.I): continue
            rec = dict(comment_id=c["id"], media_id=row["posted_media_id"], keyword=kw, username=c.get("username", ""),
                       comment=c.get("text", "")[:100], dm="", public="", at=now.isoformat(timespec="minutes"), error="")
            try:
                if kw in CUSTOM: msg = CUSTOM[kw].replace("{name}", c.get("username", "") or "there")
                elif kw in LINKS: msg = DM.format(name=NAMES.get(kw, kw.title() + " Checklist"), link=LINKS[kw])
                else: msg = GENERIC.format(kw=kw)
                private_reply(c["id"], msg); rec["dm"] = "sent"
            except Exception as e: rec["dm"] = "failed"; rec["error"] = str(e)[:250]
            try:
                api("POST", f"{c['id']}/replies", {"message": random.choice(PUBLIC) if rec["dm"] == "sent" else PUBLIC_NODM}); rec["public"] = "sent"
            except Exception as e: rec["public"] = "failed"; rec["error"] = (rec["error"] + " | " + str(e))[:250]
            done[c["id"]] = rec; new.append(rec)
    if new:
        with open(LOG, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader(); w.writerows(done.values())
    print("handled:", len(new), [(r["username"], r["dm"]) for r in new])

if __name__ == "__main__": main()
