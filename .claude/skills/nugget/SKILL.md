---
name: nugget
description: Teach the owner Rust through the Sawlog code. "nugget" gives one small Rust lesson drawn from this project; "nugget quiz" (or "quiz me") teaches a topic one question at a time. Use when the owner types nugget, asks for a Rust coding nugget, or asks to be quizzed on Rust.
---

# Nugget: learn Rust from this project

The owner is an engineering manager who is new to Rust. The goal is real understanding of the code in this repo, not a tour of the language. Never assume a term is known: define it the first time it appears.

## Before you start

Read `docs/learning.md` if it exists. It lists the topics already covered and the owner's weak spots. Do not repeat a covered topic unless the owner asks. If the file does not exist, treat the owner as a beginner and create it when the first topic finishes.

## Mode 1: `nugget`

Give exactly one lesson:

1. Pick one real snippet or planned design point from this repo (`NOTES.md`, the docs, the Python oracle in `python/sawlog_ref/`, or Rust code once it exists). Name where it comes from.
2. Teach one idea, with a short code example (under 15 lines).
3. Say why it matters for Sawlog in one or two sentences.
4. Stop. Offer `nugget quiz` on the idea. Do not stack a second lesson.

Keep the whole answer short. If the owner asks "what is X", answer in a few lines and offer to go deeper; do not dump a glossary.

## Mode 2: `nugget quiz`

Teach a topic as a sequence of small questions.

- Start with a summary of the topic of at most eight short bullets, if the owner has not seen the ideas yet. Ask which topic if none was named; suggest the next one from `docs/learning.md`.
- Ask **one question per turn**, then stop and wait. Never ask two at once, and never show the answer first.
- Prefer questions about short code: "will this compile, and why?" or "what does this print?". Use a design question from Sawlog now and then.
- Each question builds on the last. About five to six questions cover a topic.
- When the answer is right, confirm it in one line, add the one thing worth remembering, then ask the next question.
- When the answer is wrong or partly wrong, say so plainly and kindly. Point at the exact slip (for example "your answer fits `1..=3`, not `1..3`"), explain the rule, then ask a new question that tests the same rule.
- When the owner says the syntax is unfamiliar, stop quizzing, explain the syntax line by line, then ask the same question again.
- Do not ask the owner to run anything. Where output matters, state it as part of the question.
- At the end, list what the owner now knows in four or five bullets and offer the next topic. Offer at most two choices.

## Suggested topic order

1. Ownership, moves and borrowing (`&`, `&mut`)
2. `Vec` and slices (`&[u8]`), ranges
3. Iterators and closures (`for`, `.map`, `|x| ...`)
4. `Option` and `match`
5. `Result` and the `?` operator
6. Structs, methods and traits
7. Modules and crates (including how Cargo pulls in `memchr` and Rayon)
8. Threads and sharing data between them (Rayon)

## Update the log

After a topic finishes, add or update an entry in `docs/learning.md`:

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
