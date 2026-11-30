---
status: accepted
---

# The app, not the Tutor, grades Quiz answers and changes Mastery

Amends [ADR-0005](0005-orchestrator-with-subagents-as-tools.md).

The Tutor writes each Quiz, including its answer key and a reference answer, but it never decides whether an answer was correct. When the User answers, app code grades before the Tutor's run resumes: an option answer is compared with the answer key, and a free-text answer goes to a Grader run that the app starts with a brief built from the Quiz. The app then writes the Learning Events and applies the Mastery state machine, and the Tutor receives the verdicts as the `ask_quiz` result. The only Learning Event the Tutor can report is `explained`, which can move a Concept from `unseen` to `introduced` and no further.

The earlier design had the Tutor call a `grade_answer` tool and then report the outcome through `record_learning_event`. That made the one piece of durable state in the product depend on the model choosing to call the Grader, relaying its verdict faithfully, and reporting option answers honestly, all enforced only by a prompt. We rejected it because a model that skips a step or is misled by text in a Source could then record a correct answer that never happened. Putting the grade on the code path means the rule holds whatever the model does, and it gives one clear statement of the boundary: the model has judgment over teaching, and code owns state.

## Consequences

- `grade_answer` and `record_learning_event` are removed. The Tutor gets `mark_explained` and nothing else that touches Mastery. The Grader is no longer a tool of the Tutor (the part of ADR-0005 this amends); the Researcher still is.
- No Subagent holds a tool that changes stored state. A Grader run is stored as an agent run linked to the `ask_quiz` call's `tool_use_id`.
- `ask_quiz` must carry the answer key and reference answer, so they have to be kept out of every event and API response until the Quiz is answered or skipped.
- The Grader's evidence quotes are checked by code against the chunks it retrieved; any quote that can't be found is dropped. Not built yet: the Grader has no Source search, so until it does, `verdict_of` (`services/learning/grader.py`) drops every quote.
- Answers given outside a Quiz are never graded and never move Mastery. The Tutor can still discuss them.
- The Grader's verdict is trusted to change state, so its accuracy has to be measured against human labels (Experiment 1 in the v1 spec) rather than assumed.
- A Grader failure leaves the answer ungraded and Mastery unchanged; there is no fallback to the Tutor's opinion.
