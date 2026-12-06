"""Answer engines (featured snippets, People Also Ask, voice): short direct answers in extractable shapes."""
from ..doc import words
from . import Issue, intro


def check(doc, ctx):
    out = []
    questions = [s for s in doc.sections if s.is_question]
    for s in questions:
        n = len(words(s.first_paragraph))
        if not 40 <= n <= 60:
            out.append(Issue("aeo", "answer_length",
                             f"Right under the question heading, answer it directly in 40-60 words (now {n}); details can follow in later paragraphs.",
                             s.id))

    need = 2 if doc.word_count >= 600 else 1
    if len(questions) < need:
        out.append(Issue("aeo", "few_questions",
                         "Add an FAQ section with 3 questions real searchers ask about this topic, each answered in 40-60 words.",
                         "faq", 15))

    if doc.word_count >= 500 and not any(s.has_list or s.has_table for s in doc.sections):
        longest = max(doc.sections, key=lambda s: len(words(s.body)))
        out.append(Issue("aeo", "no_list_or_table",
                         "Turn the steps, options or comparisons in this section into a bulleted list or a table.",
                         longest.id))

    first = intro(doc)
    if first:
        n = len(words(first.first_paragraph))
        if n > 60:
            out.append(Issue("aeo", "intro_not_direct",
                             f"Open with a direct answer to the page's main question in under 60 words (now {n}).",
                             first.id))
    return out
