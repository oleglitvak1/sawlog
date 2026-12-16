---
name: nugget
description: Teach the owner a programming topic through the Sawlog code, in Rust by default or in Python. "nugget" gives one small lesson drawn from this project; "nugget quiz <topic>" teaches a topic one question at a time. Accepts a topic or language as an argument, for example "nugget python basics". Use when the owner types nugget, asks for a coding nugget, asks to be taught or quizzed on Rust or Python, or says "teach me <topic>".
---

# Nugget: learn to code from this project

The owner is an engineering manager who is new to Rust and wants to read the Python oracle with confidence. The goal is real understanding of the code in this repo, not a tour of a language. Never assume a term is known: define it the first time it appears.

## Arguments

The text after the skill name is: $ARGUMENTS

Read it like this:

- **Empty:** Rust, one lesson (Mode 1). Take the next topic from the suggested order that `docs/learning.md` does not list as covered.
- **A language** (`python`, `rust`), alone or with a topic (`python basics`, `rust iterators`): use that language. If no language is named, use Rust.
- **A topic** with no language (`ownership`, `closures`): use Rust, unless the topic only exists in Python.
- **The word `quiz`, or a phrase like "quiz me", anywhere in it:** Mode 2 on the topic named. If there is no topic, take the next unfinished one.
- **Anything vague** (`stuff about the parser`): make your best guess, say in one line what you chose, and offer to switch.

If the owner types a request in plain words instead of using the skill name, apply the same rules.

## Before you start

Read `docs/learning.md` if it exists. It lists, per language, the topics already covered and the owner's weak spots. Do not repeat a covered topic unless the owner asks. If the file does not exist, treat the owner as a beginner in that language and create it when the first topic finishes.

## Mode 1: one lesson

Give exactly one lesson:

1. Pick one real snippet or planned design point from this repo (`NOTES.md`, the docs, the Python oracle in `python/sawlog_ref/`, or Rust code once it exists). Name where it comes from.
2. Teach one idea, with a short code example (under 15 lines).
3. Say why it matters for Sawlog in one or two sentences.
4. Stop. Offer a quiz on the idea. Do not stack a second lesson.

Keep the whole answer short. If the owner asks "what is X", answer in a few lines and offer to go deeper; do not dump a glossary.

## Mode 2: quiz

Teach a topic as a sequence of small questions.

- Start with a summary of the topic of at most eight short bullets, if the owner has not seen the ideas yet.
- Ask **one question per turn**, then stop and wait. Never ask two at once, and never show the answer first.
- For Rust, prefer "will this compile, and why?". For Python, prefer "what does this print?" or "what does this return for this input?". Use a design question from Sawlog now and then.
- Each question builds on the last. About five to six questions cover a topic.
- When the answer is right, confirm it in one line, add the one thing worth remembering, then ask the next question.
- When the answer is wrong or partly wrong, say so plainly and kindly. Point at the exact slip (for example "your answer fits `1..=3`, not `1..3`"), explain the rule, then ask a new question that tests the same rule.
- When the owner says the syntax is unfamiliar, stop quizzing, explain the syntax line by line, then ask the same question again.
- Do not ask the owner to run anything. Where output matters, state it as part of the question.
- At the end, list what the owner now knows in four or five bullets and offer the next topic. Offer at most two choices.

## Suggested topic order

**Rust**

1. Ownership, moves and borrowing (`&`, `&mut`)
2. `Vec` and slices (`&[u8]`), ranges
3. Iterators and closures (`for`, `.map`, `|x| ...`)
4. `Option` and `match`
5. `Result` and the `?` operator
6. Structs, methods and traits
7. Modules and crates (including how Cargo pulls in `memchr` and Rayon)
8. Threads and sharing data between them (Rayon)

**Python** (use `python/sawlog_ref/analyzer.py` and `loggen.py` for examples)

1. Basics: values, types, `if`, loops, functions
2. Lists, tuples, dicts and sets
3. Strings and bytes, and why logs are read as bytes
4. Comprehensions, generators and iterators
5. Files, `with`, and reading big inputs a line at a time
6. Classes and dataclasses
7. Regular expressions and how a log line becomes a template
8. Tests (`unittest`) and what a differential test compares

## Update the log

After a topic finishes, add or update an entry in `docs/learning.md`, under a heading for its language (`# Rust`, `# Python`):

```
## <topic>
- Date: <date>
- Covered: <one line>
- Slips: <the one or two things the owner got wrong, or "none">
```

Keep it short. This file is a progress note for the next session, not a spec. Do not edit any other file, and do not touch `placeholder/`.

## Rules

- No jargon without a definition at first use.
- One idea at a time. If you catch yourself listing more than a handful of items, cut it down.
- Facts about this repo come from reading the files, not from memory. If the Rust code is not written yet, say so and use the design in `NOTES.md` or the docs.
- Never reveal an answer before the owner has tried.
