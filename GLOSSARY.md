# AI Tutor

A local, single-person tutor that helps someone learn new concepts by conversing with a Claude-powered agent.

## People

**User**:
The one person on this machine who is learning with the tutor. There is exactly one User and no login.
_Avoid_: Learner, student, account. When talking about a Claude message whose role is `user`, say "user-role message", never just "user".

**Tutor**:
The agent that teaches the User: it decides each move (probe, explain, quiz) within a Conversation. It writes Quizzes but does not decide whether an answer was correct.
_Avoid_: Bot, assistant, AI

**Subagent**:
A specialist agent that does one focused job in a fresh context and returns a single result. It never talks to the User.
_Avoid_: Worker, helper, child agent

**Researcher**:
The Subagent that answers a research question by searching Sources and the web, then returns a short cited brief.

**Grader**:
The Subagent that judges a User's free-text Quiz answer, checking Sources when relevant ones exist, and reports whether it is correct and any misconception. Its verdict, not the Tutor's, is what counts toward Mastery.

**Visualizer**:
The Subagent that builds one Visual on the Tutor's request. Only the Tutor decides when a Visual is worth making. (Planned for v1.5.)

**Planner**:
The Subagent that turns a User's goal into a Mastery Path. (Planned for v2.)

## Learning

**Concept**:
A single idea the User is learning, such as "backpropagation". Concepts outlive any one Conversation.
_Avoid_: Topic, subject, skill, lesson

**Conversation**:
One chat thread between the User and the Tutor. Free-form: it may touch many Concepts.
_Avoid_: Session, chat, thread

**Mastery**:
How well the User currently knows a Concept, one of `unseen`, `introduced`, `practicing`, `mastered`.
_Avoid_: Progress, score, level

**Learning Event**:
Something recorded about a Concept: that the Tutor explained it, or how the User answered a Quiz question. Learning Events are the only thing that changes Mastery, and only an answered Quiz question can raise it past `introduced`.
_Avoid_: Activity, interaction, result

**Prerequisite**:
A Concept that should be understood before another one. Prerequisites link Concepts into a graph. (Planned for v2.)

**Mastery Path**:
An ordered route through Concepts and their Prerequisites that leads to a goal the User states, such as "understand transformers". (Planned for v2.)
_Avoid_: Curriculum, roadmap, course

**Memory Note**:
One thing the Tutor remembers about the User across Conversations: a stated preference, or a misconception tied to a Concept. The User can see and delete them. (Planned for v2.)
_Avoid_: Learner fact, profile, memory item

**Quiz**:
A short set of questions the Tutor poses inside a Conversation to check the User's understanding of a Concept.
_Avoid_: Test, exam, assessment

**Answer key**:
The option the Tutor marks as correct for a Quiz question when it writes the Quiz. The User does not see it until the Quiz is answered or skipped.
_Avoid_: Correct option, solution

**Reference answer**:
The answer the Tutor writes for a Quiz question that allows free text. The Grader judges the User's answer against it.
_Avoid_: Model answer, expected answer (that is a field in the eval goldens)

## Material

**Source**:
A PDF the User uploaded as optional reference material the Tutor can search and cite. The Tutor otherwise teaches from its own knowledge. Web search results are not Sources.
_Avoid_: Document, file, reference

**Visual**:
A small interactive page that shows one idea within a Concept, which the User can manipulate, such as a projectile whose launch angle a slider sets. It is teaching material, not a Learning Event, so it never changes Mastery. (Planned for v1.5.)
_Avoid_: Visualization, diagram, widget, animation, demo (that is demo mode)

**Library**:
All the User's Sources together. Every Conversation searches the whole Library.
_Avoid_: Corpus, knowledge base, collection

## Agent

**Trace**:
The record of what the Tutor did during one reply: tool calls and results, retrieved chunks, Subagent runs, Quiz pauses, thinking summaries, and what each step cost.
_Avoid_: Log, steps, history
