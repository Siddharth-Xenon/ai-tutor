# Eval goldens

> **Status: provisional.** The retrieval format was approved on 2026-11-30 so the synthetic dataset can be generated. The grading and routing formats were added the same day in the spec revision and have not been approved yet. We expect to revisit all three.

Three files, one per experiment in the v1 spec. Each holds one JSON object per line.

| File | Experiment | What a line is |
|---|---|---|
| `retrieval.jsonl` | 2: which retrieval configuration should be the default? | A question with the passages that answer it |
| `grading.jsonl` | 1: is the Grader right, and does isolating it matter? | A free-text Quiz answer with the author's label |
| `routing.jsonl` | 3: does the Tutor search when it should? | A first message with whether the Tutor should search Sources |

Every `source` must name a PDF in `evals/corpus/`. The eval indexes that folder into a temporary index on every run and never touches the User's Library.

## Fields shared by all three files

| Field | Required | Type | Meaning |
|---|---|---|---|
| `id` | yes | string | Stable unique id, e.g. `g-001`. Never reuse an id. |
| `split` | yes | `dev` \| `test` | Prompts and settings are tuned on `dev` only. Reported numbers come from `test`. Never move an item from `test` to `dev`. |
| `concept` | no | string | The Concept the item is about, for slicing results. |

## `retrieval.jsonl`

| Field | Required | Type | Meaning |
|---|---|---|---|
| `question` | yes | string | What a User might ask. Used as DeepEval `input`. |
| `expected_answer` | yes | string | A correct, self-contained answer grounded only in the evidence. Used as DeepEval `expected_output`. |
| `evidence` | yes | array, 1 or more items | The passages that answer the question. |
| `evidence[].source` | yes | string | PDF file name in `evals/corpus/`, e.g. `deep-learning-ch4.pdf`. |
| `evidence[].page` | yes | integer | 1-based page number where the quote appears. |
| `evidence[].quote` | yes | string | Copied **word for word** from that page (one sentence, at most 40 words). Never paraphrase. |
| `difficulty` | no | `easy` \| `medium` \| `hard` | For slicing results. |
| `origin` | yes | `synthetic` \| `human` | How the golden was produced. Results are reported separately for each. |
| `reviewed` | yes | boolean | `true` once a human has checked it. Only reviewed goldens are in the reported set. |

```json
{"id": "g-001", "split": "test", "question": "Why does a learning rate that is too high cause divergence?", "expected_answer": "Each update overshoots the minimum, so the loss grows instead of shrinking.", "evidence": [{"source": "deep-learning-ch4.pdf", "page": 12, "quote": "If the learning rate is too large, gradient descent can overshoot the minimum"}], "concept": "learning rate", "difficulty": "medium", "origin": "synthetic", "reviewed": false}
```

### How a retrieval golden is scored

- **Deterministic (recall@5, MRR):** a retrieved chunk is a hit for an evidence item if it comes from the same `source` and `page` and contains the `quote` (fuzzy match, tolerant of whitespace and hyphenation). A golden's recall is the share of its evidence items hit in the top k.
- **Reachability check:** before scoring, the run checks that every quote lies wholly inside at least one indexed chunk. A golden that fails is counted as "unreachable" and reported separately. Quotes are kept to one short sentence so that the chunk overlap always covers them; this is what keeps the scores comparable when chunking changes.
- **LLM-judged (DeepEval, Claude as judge):** on the baseline and the best configuration only, a plain answer step answers from the retrieved chunks. Faithfulness and a G-Eval correctness check against `expected_answer` grade that answer. The answer step is not the Tutor. The judge's numbers are reported only beside its agreement with 30 answers the author labelled.

### Rules for the generator

1. Quotes must be exact substrings of the page's text, one sentence, at most 40 words.
2. The `expected_answer` must be answerable from the evidence alone.
3. Include some multi-evidence questions (two passages, possibly on different pages).
4. Avoid questions whose answer is a single word that appears on many pages.
5. Include human-written questions that do not reuse the passage's wording.

## `grading.jsonl`

About 120 items (40 `dev`, 80 `test`). The answer text may be drafted with a model. The `label` and `misconception` are always the author's own judgment; they are the ground truth and are never generated.

| Field | Required | Type | Meaning |
|---|---|---|---|
| `question` | yes | string | The Quiz question. |
| `reference_answer` | yes | string | The answer the Tutor would supply with the Quiz. |
| `answer` | yes | string | The User's free-text answer to grade. |
| `label` | yes | `correct` \| `incorrect` | Would this answer count toward Mastery? |
| `misconception` | yes | string \| null | The misunderstanding a wrong answer shows, in a few words. `null` when correct. |
| `kind` | yes | `clear_correct` \| `clear_wrong` \| `partly_right` \| `right_words_wrong_idea` \| `unusual_words_right_idea` | For slicing results. The last three are where graders fail. |
| `teaching_context` | yes | string | The explanation the Tutor gave before asking. Used only for the in-context comparison. |
| `evidence` | no | array of `{source, page}` | Present when the question comes from the eval corpus. Used for the Sources comparison. |

```json
{"id": "a-001", "split": "test", "concept": "learning rate", "question": "Why can a learning rate that is too high make training diverge?", "reference_answer": "Each step overshoots the minimum, so the loss grows instead of shrinking.", "answer": "Because the model learns too fast and memorises the training data.", "label": "incorrect", "misconception": "confuses divergence with overfitting", "kind": "right_words_wrong_idea", "teaching_context": "The learning rate sets how far each update moves the weights. Too small and training crawls; too large and each update jumps past the minimum."}
```

Scored against `label`: agreement, Cohen's kappa, false-accept rate and false-reject rate. The misconception the Grader names is checked by hand on the `test` split.

## `routing.jsonl`

About 50 first messages, run against a fixed Library made of the eval corpus.

| Field | Required | Type | Meaning |
|---|---|---|---|
| `message` | yes | string | The User's first message in a new Conversation. |
| `should_search` | yes | boolean | Should the Tutor's first response search Sources (`search_sources` or `research`)? |
| `kind` | yes | `explicit_reference` \| `covered_unnamed` \| `not_covered` \| `small_talk` \| `recent_fact` | For slicing results. |

```json
{"id": "r-001", "split": "test", "message": "Can you walk me through what my chapter 4 notes say about momentum?", "should_search": true, "kind": "explicit_reference"}
```

Scored with no judge: precision and recall of the search decision in the Tutor's first response.
