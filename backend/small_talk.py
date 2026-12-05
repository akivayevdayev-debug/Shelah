"""
A short friendly reply to a message that is only small talk ("hello",
"shalom", "thanks!", "привет", "مرحبا"), in the page's language.

Both ask routes (asgi.py `/ask`, backend/routes_conversations.py) check this
before anything else runs, so a greeting gets "Hi! How can I help you today?"
at once, with no source search, no sources and no model call. Only a message
made entirely of greeting, thanks or goodbye phrases (plus an addressee such
as "there" or "Sh'elah") counts: "shalom" alone is a greeting, "what is shalom
used for?" or "when do we say shalom aleichem?" is a question and goes the
normal way.

Kept free of heavy imports: it runs on every ask.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

from backend import answer_language

GREETING = "greeting"
THANKS = "thanks"
GOODBYE = "goodbye"

# The `error` tag of a small-talk result: not a failure and not a block, just
# the marker the routes use to skip the answer pipeline.
ERROR_TAG = "small_talk"

# Longest message (after normalizing) that can still be small talk.
_MAX_CHARS = 60

# Written as people type them; normalize() runs over them below.
_PHRASES: dict[str, tuple[str, ...]] = {
    GREETING: (
        # English, and the Hebrew greetings English speakers write in Latin letters
        "hi", "hello", "hey", "heya", "hiya", "howdy", "yo", "greetings", "hello hello",
        "good morning", "good afternoon", "good evening", "good day", "morning",
        "how are you", "how are you doing", "how r u", "hows it going", "whats up", "sup",
        "shalom", "shabbat shalom", "shabbos shalom", "good shabbos", "gut shabbos", "shavua tov",
        "chag sameach", "boker tov", "erev tov", "ma nishma", "ma shlomcha", "ma shlomech",
        # Hebrew
        "שלום", "היי", "הי", "הלו", "אהלן", "בוקר טוב", "ערב טוב", "צהריים טובים", "שבת שלום",
        "שבוע טוב", "חג שמח", "מה נשמע", "מה שלומך", "מה קורה", "מה המצב",
        # Spanish
        "hola", "buenos dias", "buenas tardes", "buenas noches", "buenas", "que tal", "como estas",
        # Russian
        "привет", "здравствуйте", "здравствуй", "приветствую", "добрый день", "доброе утро",
        "добрый вечер", "как дела",
        # French
        "bonjour", "bonsoir", "salut", "coucou", "ca va", "comment ca va", "comment allez vous",
        # German
        "hallo", "guten morgen", "guten tag", "guten abend", "servus", "moin", "wie gehts",
        "wie geht es dir", "wie geht es ihnen",
        # Arabic
        "مرحبا", "اهلا", "أهلا", "اهلا وسهلا", "أهلا وسهلا", "السلام عليكم", "سلام", "صباح الخير",
        "مساء الخير", "كيف حالك",
    ),
    THANKS: (
        "thanks", "thank you", "thank you so much", "thanks so much", "thanks a lot", "many thanks",
        "thx", "ty", "much appreciated", "todah", "toda", "toda raba", "todah rabah", "yasher koach",
        "תודה", "תודה רבה", "תודה לך", "יישר כח", "ישר כח", "ישר כוח",
        "gracias", "muchas gracias", "mil gracias",
        "спасибо", "большое спасибо", "благодарю",
        "merci", "merci beaucoup", "merci bien",
        "danke", "danke schon", "dankeschon", "danke sehr", "vielen dank",
        "شكرا", "شكرا جزيلا", "شكرا لك",
    ),
    GOODBYE: (
        "bye", "goodbye", "good bye", "bye bye", "see you", "see ya", "good night", "lehitraot",
        "ביי", "להתראות", "לילה טוב",
        "adios", "hasta luego", "chao",
        "пока", "до свидания",
        "au revoir", "a bientot", "bonne nuit",
        "tschuss", "auf wiedersehen", "gute nacht",
        "مع السلامة", "وداعا",
    ),
}

# Words that may go with a greeting without making it a question.
_EXTRAS = (
    "there", "all", "everyone", "friend", "again", "very much", "so much", "a lot", "ok", "okay",
    "great", "cool", "nice", "awesome", "perfect", "shelah", "sheelah", "sh elah", "rabbi", "rav",
    "שאלה", "חבר", "amigo", "a todos", "друг", "всем", "tout le monde", "mon ami", "zusammen",
    "يا صديقي",
)

_REPLIES: dict[str, dict[str, str]] = {
    "en": {
        GREETING: "Hi! How can I help you today? Ask me anything about Jewish law, texts or practice.",
        THANKS: "You're welcome! Is there anything else I can help you with?",
        GOODBYE: "Goodbye! Come back any time you have a question.",
    },
    "he": {
        GREETING: "שלום! איך אפשר לעזור היום? אפשר לשאול כל שאלה בהלכה, במקורות או במנהגים.",
        THANKS: "בשמחה! יש עוד משהו שאפשר לעזור בו?",
        GOODBYE: "להתראות! אפשר לחזור בכל פעם שיש שאלה.",
    },
    "es": {
        GREETING: "¡Hola! ¿En qué puedo ayudarte hoy? Pregúntame lo que quieras sobre la ley judía, sus textos o sus costumbres.",
        THANKS: "¡De nada! ¿Hay algo más en lo que pueda ayudarte?",
        GOODBYE: "¡Adiós! Vuelve cuando tengas una pregunta.",
    },
    "ru": {
        GREETING: "Здравствуйте! Чем могу помочь? Спрашивайте о еврейском законе, текстах или обычаях.",
        THANKS: "Пожалуйста! Могу ли я ещё чем-нибудь помочь?",
        GOODBYE: "До свидания! Возвращайтесь, когда появится вопрос.",
    },
    "fr": {
        GREETING: "Bonjour ! Comment puis-je vous aider aujourd'hui ? Posez-moi vos questions sur la loi juive, ses textes ou ses coutumes.",
        THANKS: "Avec plaisir ! Puis-je vous aider pour autre chose ?",
        GOODBYE: "Au revoir ! Revenez quand vous avez une question.",
    },
    "de": {
        GREETING: "Hallo! Wie kann ich Ihnen heute helfen? Fragen Sie mich alles über jüdisches Recht, seine Texte oder Bräuche.",
        THANKS: "Gern geschehen! Kann ich Ihnen sonst noch helfen?",
        GOODBYE: "Auf Wiedersehen! Kommen Sie wieder, wenn Sie eine Frage haben.",
    },
    "ar": {
        GREETING: "مرحبًا! كيف يمكنني مساعدتك اليوم؟ اسألني عن الشريعة اليهودية أو نصوصها أو عاداتها.",
        THANKS: "على الرحب والسعة! هل هناك شيء آخر يمكنني مساعدتك فيه؟",
        GOODBYE: "مع السلامة! عُد متى كان لديك سؤال.",
    },
}


def normalize(text: Any) -> str:
    """Lower case, no accents, niqqud, tanween or apostrophes, punctuation and
    emoji as spaces, one space between words."""
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    bare = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    bare = re.sub(r"['’׳`]", "", bare)
    return " ".join(re.sub(r"[^\w\s]|_", " ", bare).split())


# Built from the normalized phrases, so "أهلا", "здравствуйте" and "ça va"
# match the way normalize() leaves a message.
_KIND_OF = {normalize(phrase): kind for kind, phrases in _PHRASES.items() for phrase in phrases}
_EXTRA_WORDS = {normalize(extra) for extra in _EXTRAS}
_PATTERN = re.compile(
    "|".join(re.escape(phrase) for phrase in sorted({*_KIND_OF, *_EXTRA_WORDS}, key=len, reverse=True))
)


def kind(text: Any) -> Optional[str]:
    """GREETING, THANKS or GOODBYE when the whole message is small talk, else
    None. With both a greeting and thanks ("hi, thanks") thanks wins."""
    message = normalize(text)
    if not message or len(message) > _MAX_CHARS:
        return None
    found = set()
    position = 0
    while position < len(message):
        match = _PATTERN.match(message, position)
        end = match.end() if match else -1
        # A phrase must end at a word boundary ("hi" is not the start of "hilchot").
        if match is None or (end < len(message) and message[end] != " "):
            return None
        found.add(_KIND_OF.get(match.group(0)))
        position = end + 1
    for wanted in (THANKS, GOODBYE, GREETING):
        if wanted in found:
            return wanted
    return None


def reply(text: Any, language: Any) -> Optional[str]:
    """The reply to a small-talk message in the page's language, else None."""
    found = kind(text)
    if found is None:
        return None
    return _REPLIES[answer_language.normalize(language)][found]


def result(text: Any, language: Any) -> Optional[dict[str, Any]]:
    """An ask result (the shape the ask routes read) for a small-talk message:
    the reply alone, with no sources. None for anything else."""
    answer = reply(text, language)
    if answer is None:
        return None
    return {
        "answer": answer,
        "confidence": 1,
        "error": ERROR_TAG,
        "is_fallback": False,
        "security": {},
    }
