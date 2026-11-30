"""The Vycard help bot.

A small, dependency-free answer engine: it normalises the visitor's question,
scores it against a curated set of help topics (word overlap + phrase bonuses)
and answers with the best match, plus a couple of follow-up questions. It never
leaves the server and never answers anything it does not know about.
"""
import re

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could", "do", "does",
    "for", "from", "get", "got", "has", "have", "how", "i", "if", "in", "into", "is", "it",
    "its", "me", "my", "of", "on", "or", "our", "please", "so", "som", "the", "their",
    "them", "there", "this", "to", "up", "us", "was", "we", "what", "when", "where",
    "which", "who", "why", "with", "you", "your", "im", "ive", "dont", "cant", "wont",
    "want", "wants", "need", "like", "just", "tell", "let", "know", "about", "also",
}

SYNONYMS = {
    "pic": "photo", "pics": "photo", "picture": "photo", "pictures": "photo", "image": "photo",
    "avatar": "photo", "profile-picture": "photo",
    "colour": "color", "colours": "color", "colors": "color",
    "template": "design", "theme": "design", "look": "design", "layout": "design",
    "icard": "card", "i-card": "card", "bizcard": "card", "business": "card",
    "contact": "card", "businesscard": "card",
    "mails": "email", "mail": "email",
    "phone-number": "phone", "tel": "phone",
    "hyperlink": "link", "url": "link", "links": "link",
    "publish": "share", "post": "share", "posted": "share",
    "signup": "sign up", "login": "log in", "logon": "log in", "logout": "log out",
    "register": "sign up", "registration": "sign up",
    "bio": "bio", "username": "username", "handle": "username",
    "cv": "vcf", "contactcard": "vcf", "download": "vcf",
}

TOPICS = [
    {
        "id": "start",
        "keywords": ["start", "begin", "first", "new", "use", "overview", "vycard"],
        "phrases": ["what is vycard", "how does vycard work", "what can you do", "what is this",
                    "how do i start", "getting started", "help me", "what is this site"],
        "answer": {
            "text": "Vycard gives you one public page for everything you share, plus a digital I-card you can swap with other members. Three things to know:",
            "bullets": [
                "<b>Your page</b> — at /yourusername: name, photo, bio and links.",
                "<b>Your I-card</b> — a business card with job title, phone, email and website.",
                "<b>Your inbox</b> — cards other people send you, ready to save to your phone.",
            ],
            "actions": [{"label": "Create a free page", "href": "/register", "kind": "btn"}],
            "followups": ["How do I add a link?", "What is an I-card?", "How do I upload a profile photo?"],
        },
    },
    {
        "id": "signup",
        "keywords": ["sign", "account", "free", "email", "password", "username", "create"],
        "phrases": ["sign up", "create an account", "create account", "register", "new account",
                    "make an account", "get started"],
        "answer": {
            "text": "Signing up takes about a minute:",
            "bullets": [
                "Pick a name and a username (3–30 letters, numbers or underscores).",
                "Use a valid email and a password of at least 8 characters.",
                "Your page is live immediately at /yourusername — no approval needed.",
            ],
            "actions": [{"label": "Sign up", "href": "/register", "kind": "btn"}],
            "followups": ["Can I change my username?", "How do I log in?", "Is it free?"],
        },
    },
    {
        "id": "login",
        "keywords": ["log", "signin", "signin", "forgot", "reset", "password", "cant", "trouble"],
        "phrases": ["log in", "sign in", "forgot my password", "cant log in", "reset password",
                    "login problems", "password not working"],
        "answer": {
            "text": "Log in with either your email, or your username and password. Two things that trip people up:",
            "bullets": [
                "Usernames and emails are case-sensitive-free — Vycard lowercases them, so spaces are what break them.",
                "If you've forgotten your password, use the contact link in the footer and we'll help you recover the account.",
            ],
            "actions": [{"label": "Go to log in", "href": "/login", "kind": "ghost"}],
            "followups": ["How do I sign up?", "How do I log out?"],
        },
    },
    {
        "id": "username",
        "keywords": ["username", "handle", "url", "page", "address", "custom", "domain", "rename"],
        "phrases": ["change my username", "my url", "custom domain", "page address", "change username"],
        "answer": {
            "text": "Your page lives at <code>/yourusername</code> — for example <code>/maya</code>. Usernames can't be changed once picked (they're reserved for you so old links keep working), and custom domains aren't supported yet.",
            "followups": ["How do I share my page?", "What is an I-card?", "How do I add a link?"],
        },
    },
    {
        "id": "page",
        "keywords": ["page", "profile", "name", "bio", "photo", "theme"],
        "phrases": ["my page", "edit my page", "my profile", "edit my profile", "profile settings", "change my bio",
                    "edit my bio", "change my name", "edit my name", "page theme", "public page"],
        "answer": {
            "text": "Everything on your public page is edited from <b>Dashboard → Profile settings</b>:",
            "bullets": [
                "Display name and a short bio (up to 180 characters).",
                "Profile photo — upload a PNG/JPG/GIF/WEBP up to 5 MB, or paste an image link.",
                "Page theme: Midnight, Light, Sunset or Forest.",
                "Your visible links are listed underneath, each with its click count.",
            ],
            "actions": [{"label": "Open dashboard", "href": "/dashboard", "kind": "btn"}],
            "followups": ["How do I upload a profile photo?", "How do I add a link?", "Why does my page have no links?"],
        },
    },
    {
        "id": "photo",
        "keywords": ["photo", "upload", "crop", "circle", "size", "big", "large", "gif", "webp", "jpeg"],
        "phrases": ["upload a photo", "upload a profile photo", "upload a picture", "profile picture",
                    "change my photo", "photo too big", "picture is big", "picture is brought in too big",
                    "crop my photo", "crop my picture", "circle photo", "circular photo"],
        "answer": {
            "text": "Your picture appears as a circle everywhere. On upload Vycard crops the centre square and resizes it to 480 × 480 automatically, so odd-shaped photos (wide banners, tall portraits) still look right.",
            "bullets": [
                "Formats: PNG, JPG, GIF or WEBP, up to 5 MB.",
                "You can upload from your computer or paste an image URL.",
                "Tick “Remove current picture” to go back to your initial.",
            ],
            "actions": [{"label": "Upload a photo", "href": "/dashboard", "kind": "btn"}],
            "followups": ["What is an I-card?", "How do I change my card photo?"],
        },
    },
    {
        "id": "links",
        "keywords": ["link", "add", "clicks", "hide", "delete", "limit", "title", "order", "reorder", "drag"],
        "phrases": ["add a link", "add link", "my links", "how many links", "click count",
                    "hide a link", "delete a link", "rename a link", "rearrange links", "drag and drop",
                    "drag links", "reorder links", "move my links", "link order"],
        "answer": {
            "text": "Links are managed from <b>Dashboard → Add a new link</b>:",
            "bullets": [
                "Give a title (any length) and a URL — Vycard adds https:// for you if you forget.",
                "Up to 30 links per page.",
                "The eye icon hides a link from your public page without deleting it.",
                "Clicks are counted whenever a visitor taps a link; the count shows next to it.",
                "Click a link's title to rename it, or × to delete it.",
                "Drag the handle beside a link to reorder your page — on a keyboard, focus the handle and use the arrow keys.",
            ],
            "actions": [{"label": "Add a link", "href": "/dashboard", "kind": "btn"}],
            "followups": ["Why does my page have no links?", "How do I share my page?"],
        },
    },
    {
        "id": "share",
        "keywords": ["share", "publish", "card", "corner", "button", "send", "view"],
        "phrases": ["share my page", "share my card", "send my card", "swap my card", "share button",
                    "send my i card"],
        "answer": {
            "text": "Once you have an I-card, a circular card button floats in the bottom-right corner of every public page. Tap it to open a small note box and send your card to the page's owner — their inbox gets it along with your note.",
            "bullets": [
                "You need your own I-card first (it takes a minute to make).",
                "A small dot on the button shows when someone sent you a card.",
            ],
            "actions": [{"label": "Create my I-card", "href": "/card", "kind": "btn"}],
            "followups": ["What is an I-card?", "Where do I see cards I received?"],
        },
    },
    {
        "id": "icard",
        "keywords": ["card", "headline", "job", "title", "company", "phone", "website", "location", "tagline"],
        "phrases": ["what is an i-card", "what is an icard", "digital business card", "my card",
                    "create a card", "business card"],
        "answer": {
            "text": "The I-card is your digital business card. Open <b>I-card</b> to fill in a headline, job title, company, phone, email, website, location and tagline — the preview next to the form updates as you type.",
            "bullets": [
                "Your card photo is your profile picture, shown as a circle.",
                "View anyone's card at /card/username.",
                "Cards you send are snapshots, so later edits don't change cards already sent.",
            ],
            "actions": [{"label": "Create my I-card", "href": "/card", "kind": "btn"}],
            "followups": ["Can I change my card template?", "Can I change my card colour?", "How do I save a received card?"],
        },
    },
    {
        "id": "template",
        "keywords": ["template", "design", "classic", "bold", "minimal", "split", "style"],
        "phrases": ["change my card template", "card template", "card design", "card style"],
        "answer": {
            "text": "There are four card templates, picked at the top of the I-card editor:",
            "bullets": [
                "<b>Classic</b> — photo and name side by side.",
                "<b>Bold</b> — oversized name, photo on the right.",
                "<b>Minimal</b> — thin type with hairline rules.",
                "<b>Split</b> — a photo panel down the left edge.",
            ],
            "actions": [{"label": "Open the I-card editor", "href": "/card", "kind": "btn"}],
            "followups": ["Can I pick any card colour?", "What is an I-card?"],
        },
    },
    {
        "id": "colour",
        "keywords": ["color", "lime", "ink", "sky", "peach", "rose", "wheel", "custom"],
        "phrases": ["card colour", "card color", "change the colour", "pick a colour", "custom colour"],
        "answer": {
            "text": "The card colour sits under the template picker. Choose one of five presets — Lime, Ink, Sky, Peach or Rose — or open <b>Custom</b> to use the colour wheel for any colour. Press <b>Reset</b> to go back to a preset.",
            "actions": [{"label": "Change my card colour", "href": "/card", "kind": "btn"}],
            "followups": ["Can I change my card template?", "What is an I-card?"],
        },
    },
    {
        "id": "inbox",
        "keywords": ["inbox", "received", "notification", "badge", "unread", "message"],
        "phrases": ["cards i received", "my inbox", "unread cards", "notification", "sent cards"],
        "answer": {
            "text": "Your inbox holds every card other members send you, newest first. Unread cards carry a green dot and are counted on the Inbox link in the menu.",
            "bullets": [
                "Opening a card marks it as read.",
                "Remove a card when you're done with it — it won't come back.",
            ],
            "actions": [{"label": "Open my inbox", "href": "/inbox", "kind": "btn"}],
            "followups": ["How do I save a received card?", "How do I send my card?"],
        },
    },
    {
        "id": "vcf",
        "keywords": ["vcf", "save", "contacts", "addressbook", "download", "export"],
        "phrases": ["save to contacts", "save a received card", "download card", "export contact"],
        "answer": {
            "text": "Open a received card and press <b>Save to contacts</b> — Vycard downloads a .vcf file that your phone or computer imports into the address book. Email and Call buttons work from the same screen.",
            "actions": [{"label": "Open my inbox", "href": "/inbox", "kind": "btn"}],
            "followups": ["Where do I see cards I received?"],
        },
    },
    {
        "id": "delete",
        "keywords": ["delete", "remove", "deactivate", "close", "erase", "account"],
        "phrases": ["delete my account", "close my account", "remove my account", "delete my page"],
        "answer": {
            "text": "Account deletion isn't self-service yet. Get in touch through the contact link in the footer and we'll remove your page, links and cards for you.",
            "followups": ["How do I hide a link?", "How do I change my username?"],
        },
    },
    {
        "id": "privacy",
        "keywords": ["privacy", "data", "safe", "security", "secure", "private", "password", "ht"],
        "phrases": ["is it safe", "who sees my data", "is it private", "password safe"],
        "answer": {
            "text": "Your email and password are never shown on your page, and passwords are stored only as salted hashes. Your public page shows your name, photo, bio and visible links — nothing else. Cards you send include only the card fields you filled in.",
            "followups": ["Is it free?", "How do I delete my account?"],
        },
    },
    {
        "id": "pricing",
        "keywords": ["free", "cost", "pay", "price", "plan", "subscription", "premium"],
        "phrases": ["is it free", "how much does it cost", "do i have to pay", "pricing"],
        "answer": {
            "text": "Vycard is free to use, including the I-card and inbox. There's no paid plan at the moment.",
            "actions": [{"label": "Create a free page", "href": "/register", "kind": "btn"}],
            "followups": ["How do I sign up?", "What is an I-card?"],
        },
    },
    {
        "id": "search",
        "keywords": ["search", "find", "lookup", "locate", "people"],
        "phrases": ["search for someone", "find someone", "search username", "find a person",
                    "search people", "search someone"],
        "answer": {
            "text": "Use the search box at the top of any page (or open Search) and type a @username, a name, a company or a role.",
            "bullets": ["Results show each person's page and I-card buttons.",
                        "The card button next to a person sends your I-card to them straight away."],
            "actions": [{"label": "Search people", "href": "/search", "kind": "btn"}],
            "followups": ["How do I send my card?", "How do I save a contact?"],
        },
    },
    {
        "id": "qr",
        "keywords": ["qr", "code", "scan", "camera", "print", "sticker"],
        "phrases": ["qr code", "share with qr", "scan to share", "show my qr", "share a link", "card link",
                    "share my card with a qr"],
        "answer": {
            "text": "Every card has a QR code and a share link. Open <b>I-card → Share & QR</b>:",
            "bullets": ["The QR code opens your card on any phone camera — no app needed.",
                        "“Copy card link” gives you a /c/… link you can paste anywhere.",
                        "You can send it straight to WhatsApp or email from that page."],
            "actions": [{"label": "Open my I-card", "href": "/card", "kind": "btn"}],
            "followups": ["How do I save a contact?", "How do I download a .vcf file?"],
        },
    },
    {
        "id": "contacts",
        "keywords": ["saved", "address", "book", "contact"],
        "phrases": ["save a contact", "save to contacts", "my contacts", "save a card", "address book"],
        "answer": {
            "text": "Cards you keep live in <b>Contacts</b>. Open a card (from your inbox or anyone's I-card) and press <b>Save to my contacts</b>.",
            "bullets": ["Saved cards are stored encrypted — only you can read them.",
                        "Each contact has a .vcf download for your phone's address book.",
                        "Saving the same person again refreshes their details instead of duplicating them."],
            "actions": [{"label": "Open my contacts", "href": "/contacts", "kind": "btn"}],
            "followups": ["How do I download a .vcf file?", "What is an I-card?"],
        },
    },
    {
        "id": "download",
        "keywords": ["vcf", "download", "phone", "export"],
        "phrases": ["download vcf", "download a vcf file", "add to my phone", "save to my phone"],
        "answer": {
            "text": "Download .vcf links give you a contact file your phone imports in one tap:",
            "bullets": ["From a card or inbox card: “Download .vcf for my phone”.",
                        "From Contacts: the “Save .vcf” button on each card.",
                        "It includes name, phone, email, website and location."],
            "actions": [{"label": "Open my contacts", "href": "/contacts", "kind": "btn"}],
            "followups": ["How do I save a contact?", "How do I share my card?"],
        },
    },
]

SMALL_TALK = {
    "hello": "Hey! Ask me anything about Vycard — pages, links, photos, I-cards or your inbox.",
    "hi": "Hi there! I can help with your page, links, profile photo, I-card, templates, colours or inbox. What do you need?",
    "hey": "Hey! What would you like to know about Vycard?",
    "thanks": "You're welcome! Give me a shout if anything else comes up.",
    "thank": "Happy to help. Anything else?",
}

TOPIC_INDEX = {topic["id"]: topic for topic in TOPICS}
SUGGESTIONS = ["What is an I-card?", "How do I share my card with a QR code?", "How do I add a link?",
               "How do I save a contact?", "How do friends send me their card?"]

TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def normalise(text):
    text = (text or "").lower().replace("i-card", "icard")
    text = re.sub(r"[^a-z0-9\s'@]", " ", text)
    tokens = TOKEN_RE.findall(text)
    cleaned = []
    for token in tokens:
        token = token.strip("'")
        if not token or token in STOPWORDS:
            continue
        cleaned.append(SYNONYMS.get(token, token))
    return cleaned, text


def score_topic(topic, tokens, raw):
    score = 0.0
    matched = set()
    for keyword in topic["keywords"]:
        if keyword in tokens:
            score += 3
            matched.add(keyword)
        elif keyword in raw:
            score += 1.5
            matched.add(keyword)
    for phrase in topic["phrases"]:
        if phrase in raw:
            score += 6 + len(phrase.split()) * 0.5
    return score, matched


def answer(question):
    """Return {reply, bullets, actions, followups, topic, suggestions?}."""
    raw_clean = question.strip()
    if not raw_clean:
        return {
            "reply": "Ask me about Vycard and I'll point you the right way.",
            "suggestions": SUGGESTIONS,
            "topic": None,
        }
    if len(raw_clean) > 400:
        raw_clean = raw_clean[:400]

    words = raw_clean.lower().replace("@", " ").replace("?", " ").strip()
    for word, reply in SMALL_TALK.items():
        if words == word or words == word + "!":
            return {"reply": reply, "followups": SUGGESTIONS[:3], "topic": "smalltalk"}

    tokens, raw = normalise(raw_clean)
    if not tokens:
        return {
            "reply": "Could you say a little more? For example: “How do I upload a photo?”",
            "suggestions": SUGGESTIONS,
            "topic": None,
        }

    scored = []
    for topic in TOPICS:
        score, matched = score_topic(topic, tokens, raw)
        if score:
            scored.append((score, len(matched), topic))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

    if not scored or scored[0][0] < 3:
        return {
            "reply": "I'm not sure about that one yet — I'm a small helper focused on how Vycard works. Try one of these, "
                     "or ask a human via the contact link in the footer.",
            "suggestions": SUGGESTIONS,
            "topic": None,
        }

    topic = scored[0][2]
    result = {"topic": topic["id"], "reply": topic["answer"]["text"]}
    for key in ("bullets", "actions", "followups"):
        if topic["answer"].get(key):
            result[key] = topic["answer"][key]
    return result
