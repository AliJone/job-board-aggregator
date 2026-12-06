#!/usr/bin/env python3
"""
Outreach copy. compose() returns the subject and body only; full_text() and full_html() add the
signature, the postal address and the opt-out line, so no composer can drop the compliance text. The
first email quotes the posting's own requirement lines back with what the offered person brings to each,
then makes the offer, one line of proof and one easy reply.
Every message passes lint_copy() and lint_message() before it is sent or drafted.
"""

import html
import re
from collections import Counter
from email.utils import parseaddr

from outreach_match import COMPANY_YEARS_RE, QA_SKILLS, SENIOR_YEARS, skill_pattern

BUCKET_ORDER = ["technicalDebt", "hardSecurity", "highScale", "dataIntegrity", "manualArchitecture"]
# what the follow-up says the work involves; it reads after "the work involves"
PAIN_PHRASES = {
    "technicalDebt": "reworking systems you already have",
    "hardSecurity": "getting security and reliability right",
    "highScale": "systems that have to stay fast under load",
    "dataIntegrity": "data that has to stay correct",
    "manualArchitecture": "backend systems with a lot of moving parts",
}
# a design or QA posting can trip these buckets, and the sentence would be wrong for those roles
PAIN_FAMILIES = {"engineering", "mobile", "devops"}
# the rest of technicalDebt ("zero to one", "production-ready") is about building new things, not reworking
STRONG_DEBT_TERMS = {"technical debt", "trail of technical debt", "legacy monoliths", "modernize legacy", "migration",
                     "overhaul", "completely overhaul", "aggressively refactor", "refactor aggressively",
                     "spaghetti code", "code stagnation", "duct-tape fix", "rebuild the prototype",
                     "rewrite the prototype", "rewrite that buys", "unstable prototype"}
WEAK_TERMS = {
    "dataIntegrity": {"background jobs system", "database connections", "observability and logging",
                      "persistent connections", "real-world datasets", "state updates", "structured extraction",
                      "unstructured sources", "workflow automation", "workflow integrations"},
    "hardSecurity": {"asynchronous updates", "dedicated api routes", "edge optimization"},
    "highScale": {"state machines", "concurrent test suites"},
}
OFFER_LINES = {
    "skills": "We have {a} {role} with {years} of experience, including {skills} from your posting.",
    "qa": "We have {a} {role} with {years} of {skills}, which your posting asks for.",
    "plain": "We have {a} {role} with {years} of experience.",
    "pm": "We have {a} {role} with {years} of experience and multiple certifications.",
}
SLUG_SUFFIXES = {"ai": "AI", "hq": "HQ", "labs": "Labs"}
# startup domains like getzuma.com: the company is Zuma
LAUNCH_PREFIXES = ("get", "try", "use", "join", "hey", "hello", "meet", "with", "go")
# 1 to 3 capitalised words starting at every word, overlapping
NAME_SPANS_RE = re.compile(r"(?=(\b[A-Z][\w&.'-]*(?:[ \t]+[A-Z0-9][\w&.'-]*){0,2}))")
# Client review, quoted word for word; each email uses a different part so the follow-up adds something new
PROOF_FIRST = ("SayHisaab's founder and CEO, Zain Raza, hired tech leads through us and said they went "
               "\"above and beyond what was expected.\"")
PROOF_FOLLOWUP = ("When SayHisaab hired tech leads through us, its founder wrote that they \"seamlessly integrated "
                  "into our company culture right from the start.\"")
SERVICE_URL = "https://drawnonward.org/services/tech-leads-for-hire/"
# the risk is ours: they meet the person first and pay only while it works
OFFER = ("They can join your team through {agency} within a week. You interview them first, and you only pay "
         "for the weeks you keep them.")
SKILL_SHOWN = {"Node": "Node.js"}
BUILD_FAMILIES = {"engineering", "mobile", "devops"}
QUOTE_MAX_WORDS = 12
MAX_JOB_LINES = 40
YEARS_ASK_RE = re.compile(r"(?i)\b(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs?)\b")
# a quote starts after the previous clause break and stops at the next one: past it the posting asks for
# things ("distributed systems", "GraphQL") the roster cannot back up
QUOTE_START_RE = re.compile(r"[,;(:]|\.\s")
QUOTE_END_RE = re.compile(r"[,;(:]|\.(?:\s|$)| (?:built|with|using|including|such as|at|in an?|for|to) | https?\b",
                          re.I)
# a clause that starts mid-list ("and React") reads as a fragment; without the joining word it is the skill alone,
# which the echo check then drops
LEAD_JOINER_RE = re.compile(r"^(?:(?:and|or|but|plus|including|such as|as well as|&)\s+)+", re.I)
FONT = "font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.55;color:#222"
LINK = "color:#1a56db;text-decoration:none"
WORD_LIMITS = {"first": (50, 120), "followup": (20, 120)}
MAX_SUBJECT_WORDS = 6

SPAM_PHRASES = ["for free", "free trial", "free consultation", "guarantee", "guaranteed", "act now", "limited time",
                "no obligation", "risk-free", "risk free", "100%", "$$$", "click here", "urgent", "winner",
                "earn money", "best price", "cash"]
# from outreach-suite's checks.js
BANNED_WORDS = ["delve", "delves", "delving", "delved", "testament", "unwavering", "navigating", "navigate",
                "tapestry", "game-changer", "game changer", "synergy", "I hope this message finds you well"]
GENERIC_SUBJECT_RES = [re.compile(p, re.I) for p in (
    r"\bconnect(?:ing|ion)?\b", r"\bintro(?:duction)?\b", r"\breaching out\b", r"\bquick (?:note|question|chat)\b",
    r"\bpartnership\b", r"\bopportunit\w*\b", r"^(?:hi|hello|hey)\b")]
DASH_RE = re.compile(r"[—–]|(?<!-)--(?!-)")
URL_RE = re.compile(r"https?://|www\.", re.I)
PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
ALLOWED_HTML_TAGS = {"p", "br", "ul", "li", "i", "a", "div"}


def first_name(name):
    parts = (name or "").split()
    return parts[0].title() if parts else "there"


def short_title(title, max_words=4):
    title = re.split(r"[,(\[|/]| - ", title or "", maxsplit=1)[0].strip()
    words = title.split()
    return " ".join(words[:max_words]) or "engineering"


def soften_caps(text):
    """OPENLANE -> Openlane: the subject check blocks all-caps words of five letters or more."""
    return re.sub(r"(?<![A-Za-z])[A-Z]{5,}(?![A-Za-z])", lambda m: m.group(0).title(), text or "")


def _letters(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def name_from_posting(name, text):
    """The company as its own posting writes it: a phrase whose letters spell the slug ('Reflection AI' for
    reflectionai), or the slug without a launch prefix if the posting uses that at least twice (Zuma)."""
    key = _letters(name or "")
    if not key or not text:
        return None
    stripped = {key[len(p):] for p in LAUNCH_PREFIXES if key.startswith(p) and len(key) - len(p) >= 3}
    full, short = Counter(), Counter()
    for span in NAME_SPANS_RE.findall(text):
        words = span.split()
        for n in range(len(words), 0, -1):
            phrase = " ".join(words[:n]).rstrip(".,'")
            letters = _letters(phrase)
            if letters == key:
                full[phrase] += 1
            elif letters in stripped:
                short[phrase] += 1
    if full:
        return full.most_common(1)[0][0]
    if short and short.most_common(1)[0][1] >= 2:
        return short.most_common(1)[0][0]
    return None


def display_company(name, text=""):
    """The name as a person writes it: from the posting when it names itself, else a long slug-made name like
    'Reflectionai' becomes 'Reflection AI'; short ones ('Bonsai', 'Shanghai') are left alone."""
    from_posting = name_from_posting(name, text)
    if from_posting:
        return soften_caps(from_posting)
    name = (name or "").strip()
    match = re.fullmatch(r"([A-Za-z][a-z0-9]{3,}?)(ai|hq|labs)", name)
    if match and (match.group(2) != "ai" or len(name) >= 9):
        name = f"{match.group(1)[0].upper()}{match.group(1)[1:]} {SLUG_SUFFIXES[match.group(2)]}"
    return soften_caps(name)


def pain_bucket(job, family):
    """The first bucket the posting hits with a strong phrase; None outside engineering and DevOps."""
    if family not in PAIN_FAMILIES:
        return None
    text = (job.get("excerpt") or "").lower()
    for bucket in BUCKET_ORDER:
        terms = {t.lower() for t in (job.get("terms") or {}).get(bucket) or []}
        if bucket == "technicalDebt":
            terms &= STRONG_DEBT_TERMS
        elif bucket == "manualArchitecture":
            if "transaction" not in text:
                terms.discard("acid")  # "nucleic acid" in biotech postings
        else:
            terms -= WEAK_TERMS.get(bucket, set())
        if terms:
            return bucket
    return None


def join_words(items):
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _article(fit):
    # "senior" only from five years up
    return "a senior" if fit["years"] >= SENIOR_YEARS else ("an" if fit["role"][:1].lower() in "aeio" else "a")


def offer_line(fit):
    return OFFER_LINES[fit["line"]].format(a=_article(fit), role=fit["role"], years=fit["years_text"],
                                           skills=join_words(fit["skills"]) if fit["skills"] else "")


def job_lines(description, roster):
    """The posting's own lines (bullets, paragraphs) that name a roster skill or a years requirement, kept with
    the lead so an email can quote them word for word."""
    text = description or ""
    if "&lt;" in text:
        text = html.unescape(text)  # some boards send the HTML escaped
    text = re.sub(r"(?i)<br\s*/?>|</(?:li|p|div|h[1-6]|tr)>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    skills = {s for p in roster or [] for s in p.get("skills") or []} | {name for name, _ in QA_SKILLS}
    kept = []
    for raw in text.split("\n"):
        line = re.sub(r"\s+", " ", raw).strip(" -•*·\t")[:400]
        if line and (YEARS_ASK_RE.search(line) or any(skill_pattern(s).search(line) for s in skills)):
            kept.append(line)
    return kept[:MAX_JOB_LINES]


def _job_lines(job):
    # without stored lines, the flattened excerpt still splits at its " - " bullets and sentence ends, and at
    # the tags of boards that send escaped HTML, which survive flattening as literal text
    if job.get("lines"):
        return job["lines"]
    text = html.unescape(job.get("excerpt") or "")
    return [s.strip() for s in re.split(r"<[^>]+>|\s+[-•]\s+|(?<=[.!?])\s+", text) if s.strip()]


def _clean_quote(text):
    # the dash lint blocks en and em dashes, and a straight quote would end the quotation early
    text = LEAD_JOINER_RE.sub("", text.strip(" ."))
    return text.replace("–", "-").replace("—", "-").replace('"', "'").strip(" .")


def _skill_answer(fit, found):
    shown = join_words([SKILL_SHOWN.get(s, s) for s in found])
    if fit["line"] == "qa":
        return f"They have {fit['years_text']} of {shown}."
    return f"They {'build' if fit['family'] in BUILD_FAMILIES else 'work'} with {shown}."


def requirement_quotes(job, fit):
    """Up to two (their words, our answer) pairs: the posting clause naming the most of the offered person's
    skills, then a years requirement they meet, else a clause with a skill not yet quoted. Each answer comes
    from the roster, so the email claims nothing we cannot back up."""
    lines, quotes, covered = _job_lines(job), [], set()

    def skill_quote():
        best = None
        for line in lines:
            for skill in fit["skills"]:
                hit = skill_pattern(skill).search(line) if skill not in covered else None
                if not hit:
                    continue
                # up to the skill's last letter: the Go pattern takes in the comma before it
                begin = max((m.end() for m in QUOTE_START_RE.finditer(line, 0, hit.end() - 1)), default=0)
                stop = QUOTE_END_RE.search(line, hit.end())
                quote = _clean_quote(line[begin:stop.start() if stop else len(line)])
                # some patterns need the separator before the word ("Go" after a comma), which the cut removed
                found = [s for s in fit["skills"] if s not in covered and skill_pattern(s).search(f", {quote}")]
                # "You asked for "Go". They build with Go." only echoes them
                echo = _letters(quote) in {_letters(s) + end for s in found for end in ("", "js")}
                if found and not echo and len(quote.split()) <= QUOTE_MAX_WORDS:
                    key = (-len(found), len(quote))
                    if best is None or key < best[0]:
                        best = (key, quote, found)
        if best:
            covered.update(best[2])
            return best[1], _skill_answer(fit, best[2])
        return None

    def years_quote():
        for line in lines:
            for hit in YEARS_ASK_RE.finditer(line):
                if not 0 < int(hit.group(1)) <= fit["years"] or COMPANY_YEARS_RE.search(line[:hit.start()]):
                    continue
                stop = QUOTE_END_RE.search(line, hit.end())
                quote = _clean_quote(line[hit.start():stop.start() if stop else len(line)])
                # up to "experience": what follows it ("building complex") reads cut off, and a clause without
                # it names work the roster cannot back ("3 years working on B2B SaaS platforms")
                cut = re.search(r"\bexperience\b", quote, re.I)
                if cut and len(quote[:cut.end()].split()) <= QUOTE_MAX_WORDS:
                    return quote[:cut.end()], f"They have {fit['years_text']}."
        return None

    for pick in (skill_quote, years_quote, skill_quote):
        if len(quotes) < 2:
            quote = pick()
            if quote:
                quotes.append(quote)
    return quotes


def compose(lead, job, inbox, kind, settings, parent_subject=None, fit=None, parent_body=None, quote_posting=True):
    """lead: the queue row; job: the posting; fit: outreach_match.best_fit() for it. A follow-up takes the
    title and the role from the first email, so it repeats what was said even if the roster changed."""
    first = first_name(lead.get("name"))
    title = soften_caps(short_title(job.get("title")))
    if kind == "followup":
        # both subject shapes a first email uses: "<title> at <company>" and "Your <title> role"
        said = re.fullmatch(r"Your (.+) role", parent_subject or "") or re.fullmatch(r"(.+) at .+", parent_subject or "")
        offered = re.search(r"(?:We have|how) an? (?:senior )?(.+?) (?:with \d|on my team)", parent_body or "")
        role = offered.group(1) if offered else (fit or {}).get("role") or "person"
        same_job = not said or said.group(1) == title
        pain = pain_bucket(job, (fit or {}).get("family")) if same_job else None
        pain_sentence = (f" From the posting, the work involves {PAIN_PHRASES[pain]}, which is hard to put on hold."
                         if pain else "")
        return {
            "subject": f"Re: {parent_subject}",
            "body": (f"Hi {first},\n\n"
                     f"Following up on your {said.group(1) if said else title} role.{pain_sentence}\n\n"
                     f"While you look for the right full-time hire, the {role} I mentioned can take work off your "
                     "team from the first week, for a few weeks or for the long term.\n\n"
                     f"{PROOF_FOLLOWUP}\n\n"
                     f"How it works: {SERVICE_URL}\n\n"
                     "Reply \"CV\" and I will send it over."),
        }
    if not fit:
        raise ValueError("a first email needs a roster fit")
    company = display_company(lead.get("company"), job.get("excerpt"))
    subject = f"{title} at {company}" if company else ""
    if not subject or _words(subject) > MAX_SUBJECT_WORDS:
        subject = f"Your {title} role"
    quotes = requirement_quotes(job, fit) if quote_posting else []
    if quotes:
        match_text = (f"Here is how {_article(fit)} {fit['role']} on my team lines up with it:\n\n"
                      + "\n".join(f"- You asked for \"{quote}\". {answer}" for quote, answer in quotes))
    else:
        match_text = offer_line(fit)
    return {
        "subject": subject,
        "body": (f"Hi {first},\n\n"
                 f"I read your {title} posting. {match_text}\n\n"
                 f"{OFFER.format(agency=settings.agency_name)}\n\n"
                 f"{PROOF_FIRST}\n\n"
                 "Want me to send their CV?"),
    }


def _signature(settings, inbox):
    name = settings.sender_name or inbox["display_name"]
    role = f"{settings.sender_title}, {settings.agency_name}" if settings.sender_title else settings.agency_name
    return name, role, settings.sender_website


def full_text(body, settings, inbox):
    signature = "\n".join(line for line in _signature(settings, inbox) if line)
    return f"{body.rstrip()}\n\n-- \n{signature}\n"


def _html_paragraph(block):
    rows = block.split("\n")
    if all(row.startswith("- ") for row in rows):
        # the posting's words in italics, so the one-to-one match reads at a glance
        items = "".join('<li style="margin:0 0 6px">'
                        + re.sub(r'"([^"]+)"', r"<i>&ldquo;\1&rdquo;</i>", html.escape(row[2:], quote=False), count=1)
                        + "</li>" for row in rows)
        return f'<ul style="margin:0 0 14px;padding-left:20px">{items}</ul>'
    text = re.sub(r"https?://[^\s<]+", lambda m: f'<a href="{m.group(0)}" style="{LINK}">{m.group(0)}</a>',
                  html.escape(block, quote=False))
    return f'<p style="margin:0 0 14px">{text.replace(chr(10), "<br>")}</p>'


def full_html(body, settings, inbox):
    """The same email as a plain business message: Arial, a text signature, no images or tracking."""
    name, role, website = (html.escape(part or "") for part in _signature(settings, inbox))
    paragraphs = "".join(_html_paragraph(b) for b in re.split(r"\n\s*\n", body.strip()) if b.strip())
    site = (f'<div><a href="{website}" style="{LINK}">{re.sub(r"^https?://|/$", "", website)}</a></div>'
            if website else "")
    return (f'<div style="{FONT}">{paragraphs}'
            '<div style="margin-top:22px;padding-top:14px;border-top:1px solid #e3e6ea">'
            f'<div style="font-weight:bold;color:#111">{name}</div><div style="color:#555">{role}</div>{site}'
            '</div></div>')


def _words(text):
    return len((text or "").split())


def lint_copy(subject, body, kind):
    """(level, issue) pairs for the copy before the signature; any 'error' blocks the message."""
    issues = []

    def error(text):
        issues.append(("error", text))

    if PLACEHOLDER_RE.search(subject) or PLACEHOLDER_RE.search(body):
        error("unfilled {placeholder}")
    low, high = WORD_LIMITS[kind]
    if not low <= _words(body) <= high:
        error(f"body is {_words(body)} words; {kind} emails need {low}-{high}")
    if _words(subject) > MAX_SUBJECT_WORDS + (1 if kind == "followup" else 0):
        error(f"subject is longer than {MAX_SUBJECT_WORDS} words")
    if "!" in subject:
        error("exclamation mark in the subject")
    if any(len(w) >= 5 and w.isalpha() and w.isupper() for w in re.findall(r"[A-Za-z]+", subject)):
        error("all-caps word in the subject")
    if kind == "first" and subject.lower().startswith("re:"):
        error("first email subject starts with Re:")
    if kind == "followup" and not subject.startswith("Re: "):
        error("follow-up subject must start with 'Re: '")
    if len(URL_RE.findall(body)) > 1:
        error("more than one link")
    text = f"{subject}\n{body}".lower()
    for phrase in SPAM_PHRASES:
        if re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text):
            error(f"spam trigger: {phrase}")
    for phrase in BANNED_WORDS:
        if re.search(rf"(?<![a-z0-9]){re.escape(phrase.lower())}(?![a-z0-9])", text):
            error(f"banned word: {phrase}")
    if DASH_RE.search(subject) or DASH_RE.search(body):
        error("em dash, en dash or double hyphen")
    if body.count("!") > 1:
        issues.append(("warn", "more than one exclamation mark"))
    if kind == "first" and any(rx.search(subject) for rx in GENERIC_SUBJECT_RES):
        issues.append(("warn", "generic subject"))
    return issues


def _text_parts(msg):
    return [p for p in msg.walk() if not p.is_multipart()]


def lint_message(msg, kind):
    """Errors in the finished message: headers, parts, HTML and the signature."""
    errors = []
    if not parseaddr(msg.get("From", ""))[0]:
        errors.append("From has no display name")
    if not msg.get("Message-ID"):
        errors.append("no Message-ID")
    if kind == "followup" and not (msg.get("In-Reply-To") and msg.get("References")):
        errors.append("follow-up is missing In-Reply-To/References")
    parts = _text_parts(msg)
    if [p.get_content_type() for p in parts] != ["text/plain", "text/html"]:
        errors.append("message must be exactly text/plain + text/html")
        return errors
    plain, markup = parts[0].get_content(), parts[1].get_content()
    if "\n-- \n" not in plain:
        errors.append("signature missing")
    tags = {t.lower() for t in re.findall(r"<\s*/?\s*([a-zA-Z0-9]+)", markup)}
    if tags - ALLOWED_HTML_TAGS:
        errors.append(f"HTML has tags other than {'/'.join(sorted(ALLOWED_HTML_TAGS))}: "
                      f"{', '.join(sorted(tags - ALLOWED_HTML_TAGS))}")
    # the signature's website does not count: one link in what the person reads
    if len(URL_RE.findall(plain.split("\n-- \n")[0])) > 1:
        errors.append("more than one link")
    return errors
