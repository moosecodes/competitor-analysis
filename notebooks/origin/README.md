# Where Compete started

[`Multi_Agent_RAG.ipynb`](Multi_Agent_RAG.ipynb) is the course prototype the project grew from:
a straight-line LangGraph pipeline that generates research questions, searches the web, stores
the answers in one ChromaDB collection and drafts a report from what it retrieves.

Its code and outputs are from the original run (on Colab, `gpt-4o-mini`, NVIDIA). The prose has
been rewritten since: the course's instructions are gone, and a closing section, *What the
prototype got wrong*, sets out its weaknesses (research with no check it was enough, one vector
store shared by every report, citations taken on trust, no measurement, a single synchronous
run) and what replaced each one. The design notes behind those changes are in
[DESIGN.md](../../docs/DESIGN.md#where-it-started).

To run it outside Colab, set `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `TAVILY_API_KEY` in the
environment. A run calls OpenAI and Tavily, so it costs money.
