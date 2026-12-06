"""
The last read of every outreach email before it goes out. The lint in outreach_compose.py checks rules;
a small Gemini model checks what rules cannot: a quoted line that is no real requirement ("HTTP"), a fragment,
markup, another language, an answer that boasts about something trivial, a name or company that looks wrong.
"""

import json
import time

import requests

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# each model has its own free daily allowance (20 calls on a new key); on 429 the next one is asked
DEFAULT_MODEL = "gemini-3.5-flash,gemini-3.5-flash-lite"
INSTRUCTIONS = """You are the last check on one cold email from drawnonward, a small software staffing agency, to the person who posted a job. Your only job is to stop emails that would make the sender look careless or silly. Most emails are fine: hold one back only for a clear, specific problem from this list.

1. A quoted requirement (the text in 'You asked for "..."') is not a real requirement: a cut-off fragment that starts or ends mid-phrase, HTML, code, a URL or stray symbols, or text that is not in English.
2. The answer after a quote boasts about something trivial or silly for a professional hire (for example "They have HTTP experience" or "They build with Git"), or does not answer the quote.
3. The person offered clearly cannot do the job: another profession (a designer for an engineering job, a DevOps engineer for a software or design job), or a senior person for a junior or intern posting. A full-stack engineer fits frontend, backend, web, mobile-web and software engineer jobs, a mobile and full-stack engineer fits those too, a project manager fits program and delivery manager jobs, and more years than asked is fine for any job that is not junior.
4. A sentence is grammatically broken, or two bullets repeat each other.

Never hold an email back because of the recipient's first name (taken from their own LinkedIn profile), the job title or company name (copied from the posting, so they may differ from each other or name a team), the subject line, tone, length, the offer sentence, the SayHisaab quote, the closing question, a link, or the fixed wording of a follow-up.

Reply with JSON only: {"send": true or false, "problems": ["rule number: one short sentence"]}. problems is empty when send is true."""


class Reviewer:
    """review() returns (True, []) to send, (False, problems) to hold the email back, and (None, [why]) when the
    model could not be asked or gave no verdict; the sender holds the email then too, since an email nobody
    read is what this check exists to stop."""

    def __init__(self, api_key, model=DEFAULT_MODEL, session=None, timeout=45, retry_wait=30):
        self.api_key, self.timeout, self.retry_wait = api_key, timeout, retry_wait
        self.models = [m.strip() for m in model.split(",") if m.strip()]
        self.session = session or requests.Session()

    def review(self, subject, body, kind, job_title):
        email = (f"Job posting title: {job_title}\nEmail: {'first email' if kind == 'first' else 'follow-up, a week later'}"
                 f"\nSubject: {subject}\n\n{body}")
        payload = {"systemInstruction": {"parts": [{"text": INSTRUCTIONS}]},
                   "contents": [{"role": "user", "parts": [{"text": email}]}],
                   "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
        error = status = None
        for model in self.models:
            for attempt in range(2):
                if attempt:
                    time.sleep(self.retry_wait)
                try:
                    resp = self.session.post(API.format(model=model), headers={"x-goog-api-key": self.api_key},
                                             json=payload, timeout=self.timeout)
                    resp.raise_for_status()
                    verdict = json.loads(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
                except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as exc:
                    error = exc
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    if status == 429:
                        break  # this model's allowance is spent; waiting will not bring it back today
                    continue
                if isinstance(verdict, dict) and isinstance(verdict.get("send"), bool):
                    problems = [str(p)[:200] for p in verdict.get("problems") or [] if p][:5]
                    return verdict["send"], problems
                return None, ["the AI check gave no send verdict"]
        return None, [f"the AI check could not be reached ({status or error.__class__.__name__})"]
