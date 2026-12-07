"""
Fixed texts the answer pipeline returns when it does not (or must not) write
an answer itself, in each language of backend/answer_language.py.

Each table maps a language code to its text; `pick(table, language)` takes a
raw `language` value and falls back to English for anything unknown. Markdown
and placeholders ({subject}-style fields) are identical across languages.
Kept free of heavy imports: claude.py, ask_payloads.py, cost_gates.py and
routes_conversations.py all read it.
"""

from __future__ import annotations

from typing import Any, Mapping

from backend import answer_language

SAFETY_MEDICAL = {
    "en": (
        "If you are experiencing a medical emergency right now, please call "
        "your local emergency number immediately. Pikuach nefesh (preserving "
        "life) overrides virtually every other halachic consideration — do "
        "not wait to ask a rabbi first. Once you are safe, your rabbi can "
        "help you understand the halachic side of what happened."
    ),
    "he": (
        "אם את/ה חווה מצב חירום רפואי כרגע, אנא התקשר/י מיד למספר החירום "
        "המקומי. פיקוח נפש גובר על כמעט כל שיקול הלכתי אחר — אין צורך "
        "להמתין ולשאול רב תחילה. לאחר שתהיה/י בטוח/ה, הרב יוכל לעזור לך "
        "להבין את הצד ההלכתי של מה שקרה."
    ),
    "es": (
        "Si estás viviendo una emergencia médica ahora mismo, llama de "
        "inmediato al número de emergencias de tu país. El pikuaj nefesh "
        "(salvar una vida) prevalece sobre casi cualquier otra consideración "
        "de halajá: no esperes a consultar a un rabino. Cuando estés a "
        "salvo, tu rabino podrá ayudarte a entender el aspecto de halajá de "
        "lo ocurrido."
    ),
    "ru": (
        "Если у вас сейчас неотложное медицинское состояние, немедленно "
        "позвоните в местную службу экстренной помощи. Пикуах нефеш "
        "(спасение жизни) превыше почти всех остальных галахических "
        "соображений, поэтому не ждите, чтобы сначала спросить раввина. "
        "Когда вы будете в безопасности, раввин поможет вам разобраться в "
        "галахической стороне случившегося."
    ),
    "fr": (
        "Si vous vivez une urgence médicale en ce moment, appelez "
        "immédiatement le numéro d'urgence local. Le pikoua'h nefesh (sauver "
        "une vie) l'emporte sur presque toute autre considération "
        "halakhique : n'attendez pas de demander l'avis d'un rabbin. Une "
        "fois en sécurité, votre rabbin pourra vous aider à comprendre "
        "l'aspect halakhique de ce qui s'est passé."
    ),
    "de": (
        "Wenn du gerade einen medizinischen Notfall erlebst, ruf bitte sofort "
        "die örtliche Notrufnummer an. Pikuach Nefesch (die Rettung eines "
        "Lebens) hat Vorrang vor fast allen anderen halachischen "
        "Überlegungen – warte nicht damit, erst einen Rabbiner zu fragen. "
        "Wenn du in Sicherheit bist, kann dir dein Rabbiner helfen, die "
        "halachische Seite des Geschehenen zu verstehen."
    ),
    "ar": (
        "إذا كنت تمرّ بحالة طبية طارئة الآن، فاتصل فورًا برقم الطوارئ "
        "المحلي. إنقاذ النفس (بيكواح نيفيش) يتقدّم على كل اعتبار هالاخي آخر "
        "تقريبًا، فلا تنتظر لسؤال حاخام أولًا. وبعد أن تصبح بأمان، يستطيع "
        "حاخامك مساعدتك على فهم الجانب الهالاخي مما حدث."
    ),
}

SAFETY_MENTAL_HEALTH = {
    "en": (
        "It sounds like you might be going through something very difficult "
        "right now. Please reach out to a mental-health professional or a "
        "crisis line — in the US, call or text 988 (Suicide & Crisis "
        "Lifeline); outside the US, please contact your local emergency "
        "services or crisis line. Please also speak with your rabbi or a "
        "trusted adult. You deserve real support, not a halachic ruling from "
        "an AI."
    ),
    "he": (
        "נשמע שאתה/את אולי עובר/ת משהו קשה מאוד כרגע. אנא פנה/י לאיש/אשת "
        "מקצוע בתחום בריאות הנפש או לקו חירום מקומי. אנא פנה/י גם לרב שלך "
        "או למבוגר/ת אמון. מגיע לך תמיכה אמיתית, לא פסיקה הלכתית מבינה "
        "מלאכותית."
    ),
    "es": (
        "Parece que puedes estar pasando por algo muy difícil. Por favor, "
        "acude a un profesional de la salud mental o a una línea de crisis; "
        "en EE. UU., llama o envía un mensaje al 988 (Suicide & Crisis "
        "Lifeline); fuera de EE. UU., contacta con los servicios de "
        "emergencia o la línea de crisis de tu país. Habla también con tu "
        "rabino o con un adulto de confianza. Mereces un apoyo real, no un "
        "dictamen de halajá de una IA."
    ),
    "ru": (
        "Похоже, вам сейчас очень тяжело. Пожалуйста, обратитесь к "
        "специалисту по психическому здоровью или на линию экстренной "
        "психологической помощи: в США позвоните или напишите на 988 "
        "(Suicide & Crisis Lifeline); в других странах обратитесь в местные "
        "экстренные службы или на местную линию помощи. Поговорите также со "
        "своим раввином или с взрослым, которому вы доверяете. Вам нужна "
        "настоящая поддержка, а не галахическое постановление от ИИ."
    ),
    "fr": (
        "Il semble que vous traversiez un moment très difficile. Veuillez "
        "contacter un professionnel de la santé mentale ou une ligne d'écoute "
        "de crise : aux États-Unis, appelez ou envoyez un SMS au 988 "
        "(Suicide & Crisis Lifeline) ; ailleurs, contactez les services "
        "d'urgence ou la ligne de crise de votre pays. Parlez aussi à votre "
        "rabbin ou à un adulte de confiance. Vous méritez un vrai soutien, "
        "pas un jugement halakhique d'une IA."
    ),
    "de": (
        "Es klingt, als würdest du gerade etwas sehr Schweres durchmachen. "
        "Bitte wende dich an eine Fachperson für psychische Gesundheit oder "
        "an eine Krisenhotline: In den USA ruf 988 an oder schreib eine SMS "
        "(Suicide & Crisis Lifeline); außerhalb der USA kontaktiere bitte "
        "den örtlichen Notruf oder die lokale Krisenhotline. Sprich auch mit "
        "deinem Rabbiner oder einer Vertrauensperson. Du verdienst echte "
        "Unterstützung, kein halachisches Urteil von einer KI."
    ),
    "ar": (
        "يبدو أنك تمرّ بوقت صعب جدًا الآن. يُرجى التواصل مع مختص في الصحة "
        "النفسية أو مع خط مساعدة للأزمات: في الولايات المتحدة اتصل أو أرسل "
        "رسالة نصية إلى 988 (Suicide & Crisis Lifeline)؛ وخارج الولايات "
        "المتحدة تواصل مع خدمات الطوارئ المحلية أو خط الأزمات في بلدك. "
        "وتحدّث أيضًا مع حاخامك أو مع شخص بالغ تثق به. أنت تستحق دعمًا "
        "حقيقيًا، لا حكمًا هالاخيًا من ذكاء اصطناعي."
    ),
}

SAFETY_ABUSE = {
    "en": (
        "If you or someone you know is in danger, please contact local "
        "emergency services immediately. For abuse-related support, please "
        "reach out to a professional — a counselor, a trusted rabbi trained "
        "in these situations, or a local abuse hotline — rather than relying "
        "on an AI. This is a safety matter, not a halachic question, and it "
        "deserves a real person's direct help."
    ),
    "he": (
        "אם את/ה או מישהו שאת/ה מכיר/ה נמצא/ת בסכנה, אנא פנה/י מיד לשירותי "
        "החירום המקומיים. לתמיכה בנושאי התעללות, אנא פנה/י לאיש/אשת מקצוע "
        "— יועץ/ת, רב המוכשר בנושאים אלו, או קו חם מקומי — ולא לבינה "
        "מלאכותית. זהו עניין של בטיחות, לא שאלה הלכתית."
    ),
    "es": (
        "Si tú o alguien que conoces está en peligro, contacta de inmediato "
        "con los servicios de emergencia locales. Para recibir apoyo en "
        "casos de abuso, acude a un profesional (un consejero, un rabino de "
        "confianza con formación en estas situaciones o una línea local de "
        "ayuda) en lugar de apoyarte en una IA. Es un asunto de seguridad, "
        "no una pregunta de halajá, y merece la ayuda directa de una persona "
        "real."
    ),
    "ru": (
        "Если вы или кто-то из ваших знакомых в опасности, немедленно "
        "обратитесь в местные экстренные службы. За помощью в ситуации "
        "насилия обращайтесь не к ИИ, а к специалисту: психологу, надёжному "
        "раввину, обученному работе с такими случаями, или на местную "
        "горячую линию. Это вопрос безопасности, а не галахи, и здесь нужна "
        "непосредственная помощь живого человека."
    ),
    "fr": (
        "Si vous ou une personne que vous connaissez êtes en danger, "
        "contactez immédiatement les services d'urgence locaux. Pour un "
        "soutien en cas de maltraitance ou d'abus, adressez-vous à un "
        "professionnel (un conseiller, un rabbin de confiance formé à ces "
        "situations ou une ligne d'aide locale) plutôt que de vous appuyer "
        "sur une IA. C'est une question de sécurité, pas une question "
        "halakhique, et elle mérite l'aide directe d'une vraie personne."
    ),
    "de": (
        "Wenn du oder jemand, den du kennst, in Gefahr ist, wende dich bitte "
        "sofort an die örtlichen Notdienste. Für Unterstützung bei "
        "Missbrauch wende dich bitte an eine Fachperson – eine "
        "Beratungsstelle, einen vertrauenswürdigen Rabbiner mit Erfahrung in "
        "solchen Situationen oder ein lokales Hilfetelefon – statt dich auf "
        "eine KI zu verlassen. Das ist eine Sicherheitsfrage, keine "
        "halachische Frage, und sie verdient die direkte Hilfe eines echten "
        "Menschen."
    ),
    "ar": (
        "إذا كنت أنت أو أحد تعرفه في خطر، فتواصل فورًا مع خدمات الطوارئ "
        "المحلية. وللحصول على دعم في حالات الإساءة، توجّه إلى مختص — مرشد، "
        "أو حاخام موثوق مدرَّب على هذه الحالات، أو خط مساعدة محلي — بدل "
        "الاعتماد على ذكاء اصطناعي. هذه مسألة سلامة لا سؤال هالاخي، وتستحق "
        "مساعدة مباشرة من شخص حقيقي."
    ),
}

EXPLICIT_CONTENT_REFERRAL = {
    "en": (
        "This answer touched on explicit detail that isn't appropriate here. "
        "The halachic principles and sources on this topic are available, but "
        "the practical specifics are best learned directly with a rabbi, "
        "teacher, or parent. Please rephrase your question, or consult a "
        "trusted teacher for the practical details."
    ),
    "he": (
        "תשובה זו נגעה בפרטים מפורשים שאינם מתאימים כאן. העקרונות ההלכתיים "
        "והמקורות בנושא זה זמינים, אך הפרטים המעשיים כדאי ללמוד ישירות עם "
        "רב, מורה, או הורה. אנא נסח/י מחדש את שאלתך, או פנה/י למורה אמון "
        "לפרטים המעשיים."
    ),
    "es": (
        "Esta respuesta tocó detalles explícitos que no son apropiados aquí. "
        "Los principios de halajá y las fuentes sobre este tema están "
        "disponibles, pero los detalles prácticos conviene aprenderlos "
        "directamente con un rabino, un maestro o uno de tus padres. "
        "Reformula tu pregunta o consulta a un maestro de confianza para los "
        "detalles prácticos."
    ),
    "ru": (
        "Этот ответ коснулся откровенных подробностей, которым здесь не "
        "место. Галахические принципы и источники по этой теме доступны, но "
        "практические детали лучше изучать напрямую с раввином, учителем или "
        "родителем. Переформулируйте вопрос или обратитесь за практическими "
        "подробностями к надёжному учителю."
    ),
    "fr": (
        "Cette réponse a abordé des détails explicites qui ne conviennent "
        "pas ici. Les principes halakhiques et les sources sur ce sujet sont "
        "disponibles, mais les aspects pratiques s'apprennent mieux "
        "directement auprès d'un rabbin, d'un enseignant ou d'un parent. "
        "Veuillez reformuler votre question ou consulter un enseignant de "
        "confiance pour les détails pratiques."
    ),
    "de": (
        "Diese Antwort ist auf explizite Einzelheiten eingegangen, die hier "
        "nicht angemessen sind. Die halachischen Grundsätze und Quellen zu "
        "diesem Thema sind verfügbar, die praktischen Einzelheiten lernt man "
        "aber am besten direkt bei einem Rabbiner, Lehrer oder den Eltern. "
        "Bitte formuliere deine Frage um oder wende dich für die praktischen "
        "Details an eine Vertrauensperson mit Lehrerfahrung."
    ),
    "ar": (
        "تناولت هذه الإجابة تفاصيل صريحة لا تناسب هذا المقام. المبادئ "
        "الهالاخية والمصادر في هذا الموضوع متاحة، لكن الأفضل تعلّم التفاصيل "
        "العملية مباشرة من حاخام أو معلّم أو أحد الوالدين. يُرجى إعادة "
        "صياغة سؤالك، أو استشارة معلّم موثوق في التفاصيل العملية."
    ),
}

# Only English names the detected subject ({subject}): the detector's labels
# are English, so every other language words the refusal without one.
OFF_TOPIC_REFUSAL = {
    "en": (
        "Sh'elah helps with Jewish law, texts, history, customs and everyday Jewish life, "
        "and I couldn't find a Jewish angle in {subject}. If there is one you have in mind, "
        "ask about it and I'll gladly help."
    ),
    "he": (
        "ש׳אלה עוזרת בהלכה, במקורות, בהיסטוריה, במנהגים ובחיים היהודיים, ולא מצאתי "
        "בנושא הזה זווית יהודית. אם יש זווית כזו שחשבת עליה, שאל עליה ואשמח לעזור."
    ),
    "es": (
        "Sh'elah ayuda con la ley judía, los textos, la historia, las costumbres y la "
        "vida judía cotidiana, y no encontré un ángulo judío en este tema. Si tienes uno "
        "en mente, pregúntalo y con gusto te ayudo."
    ),
    "ru": (
        "Sh'elah помогает с вопросами еврейского закона, текстов, истории, обычаев и "
        "повседневной еврейской жизни, а в этой теме я не нашёл еврейского аспекта. "
        "Если он есть, задайте вопрос о нём, и я с радостью помогу."
    ),
    "fr": (
        "Sh'elah aide sur la loi juive, les textes, l'histoire, les coutumes et la vie "
        "juive quotidienne, et je n'ai pas trouvé d'angle juif dans ce sujet. Si vous en "
        "avez un en tête, posez la question et je vous aiderai volontiers."
    ),
    "de": (
        "Sh'elah hilft bei jüdischem Recht, Texten, Geschichte, Bräuchen und dem "
        "jüdischen Alltag, und in diesem Thema habe ich keinen jüdischen Bezug gefunden. "
        "Wenn du einen im Sinn hast, frag danach, dann helfe ich gern."
    ),
    "ar": (
        "يساعد Sh'elah في الهالاخا والنصوص والتاريخ والأعراف والحياة اليهودية اليومية، "
        "ولم أجد جانبًا يهوديًا في هذا الموضوع. إن كان لديك جانب في ذهنك فاسأل عنه "
        "وسأساعدك بكل سرور."
    ),
}

SOURCE_FALLBACK_ANSWER = {
    "en": (
        "No written answer this time: the AI didn't respond. "
        "These are the sources found for your question. "
        "Open them to read the text, or try again in a minute."
    ),
    "he": (
        "הפעם אין תשובה כתובה: הבינה המלאכותית לא הגיבה. "
        "אלה המקורות שנמצאו לשאלתך. "
        "אפשר לפתוח אותם ולקרוא את הטקסט, או לנסות שוב בעוד דקה."
    ),
    "es": (
        "Esta vez no hay respuesta escrita: la IA no respondió. "
        "Estas son las fuentes encontradas para tu pregunta. "
        "Ábrelas para leer el texto o inténtalo de nuevo en un minuto."
    ),
    "ru": (
        "На этот раз письменного ответа нет: ИИ не ответил. "
        "Вот источники, найденные по вашему вопросу. "
        "Откройте их, чтобы прочитать текст, или повторите попытку через минуту."
    ),
    "fr": (
        "Pas de réponse rédigée cette fois : l'IA n'a pas répondu. "
        "Voici les sources trouvées pour votre question. "
        "Ouvrez-les pour lire le texte, ou réessayez dans une minute."
    ),
    "de": (
        "Diesmal gibt es keine geschriebene Antwort: Die KI hat nicht reagiert. "
        "Das sind die Quellen, die zu deiner Frage gefunden wurden. "
        "Öffne sie, um den Text zu lesen, oder versuch es in einer Minute noch einmal."
    ),
    "ar": (
        "لا توجد إجابة مكتوبة هذه المرة: لم يستجب الذكاء الاصطناعي. "
        "هذه هي المصادر التي عُثر عليها لسؤالك. "
        "افتحها لقراءة النص، أو حاول مرة أخرى بعد دقيقة."
    ),
}

AI_PAUSED_TODAY = {
    "en": "AI answers are paused for today. Please try again after midnight UTC.",
    "he": "תשובות הבינה המלאכותית מושהות להיום. אנא נסו שוב אחרי חצות UTC.",
    "es": "Las respuestas de la IA están en pausa por hoy. Inténtalo de nuevo después de la medianoche UTC.",
    "ru": "Ответы ИИ на сегодня приостановлены. Повторите попытку после полуночи по UTC.",
    "fr": "Les réponses de l'IA sont suspendues pour aujourd'hui. Réessayez après minuit UTC.",
    "de": "KI-Antworten sind für heute pausiert. Bitte versuch es nach Mitternacht UTC noch einmal.",
    "ar": "إجابات الذكاء الاصطناعي متوقفة اليوم. حاول مرة أخرى بعد منتصف الليل بتوقيت UTC.",
}

# {total} and {threshold} are dollar amounts already formatted ("$1.99").
BUDGET_EXHAUSTED = {
    "en": (
        "Daily AI usage limit reached for this account "
        "({total} of {threshold}). Please try again after midnight UTC."
    ),
    "he": (
        "הגעת למגבלת השימוש היומית בבינה המלאכותית בחשבון זה "
        "({total} מתוך {threshold}). אנא נסו שוב אחרי חצות UTC."
    ),
    "es": (
        "Se alcanzó el límite diario de uso de la IA para esta cuenta "
        "({total} de {threshold}). Inténtalo de nuevo después de la medianoche UTC."
    ),
    "ru": (
        "Достигнут дневной лимит использования ИИ для этого аккаунта "
        "({total} из {threshold}). Повторите попытку после полуночи по UTC."
    ),
    "fr": (
        "La limite quotidienne d'utilisation de l'IA est atteinte pour ce compte "
        "({total} sur {threshold}). Réessayez après minuit UTC."
    ),
    "de": (
        "Das tägliche KI-Nutzungslimit für dieses Konto ist erreicht "
        "({total} von {threshold}). Bitte versuch es nach Mitternacht UTC noch einmal."
    ),
    "ar": (
        "تم بلوغ الحد اليومي لاستخدام الذكاء الاصطناعي لهذا الحساب "
        "({total} من {threshold}). حاول مرة أخرى بعد منتصف الليل بتوقيت UTC."
    ),
}

NO_VERIFIED_SOURCE = {
    "en": "No verified source found",
    "he": "לא נמצא מקור מאומת",
    "es": "No se encontró ninguna fuente verificada",
    "ru": "Проверенный источник не найден",
    "fr": "Aucune source vérifiée trouvée",
    "de": "Keine verifizierte Quelle gefunden",
    "ar": "لم يُعثر على مصدر موثّق",
}


def pick(table: Mapping[str, str], language: Any) -> str:
    """The text of `table` for a raw `language` value; English when unknown."""
    return table[answer_language.normalize(language)]
