# Where Compete started

[`Multi_Agent_RAG.ipynb`](Multi_Agent_RAG.ipynb) is the course prototype the project grew from:
a straight-line LangGraph pipeline that generates research questions, searches the web, stores
the answers in one ChromaDB collection and drafts a report from what it retrieves. It is kept as
it was written, apart from its headings' grading marks.

What replaced each of its weaknesses (research with no check it was enough, one vector store
shared by every report, citations taken on trust, a single synchronous run) is in
[DESIGN.md](../../docs/DESIGN.md#where-it-started).
