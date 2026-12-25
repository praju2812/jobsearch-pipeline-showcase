# RESUME_MASTER — Alex Sample (FICTIONAL CANDIDATE)

> Synthetic ground-truth file for the showcase. Every CV line and cover-letter claim the
> tailoring step produces must trace to something written here. Nothing in this file
> describes a real person.

## Education
- MSc Artificial Intelligence, Example University (graduating Jan 2027). Dissertation:
  retrieval-augmented question answering over technical documentation.
- BEng Electronic Engineering, Example Institute.

## Availability
- Available full-time from March 2027.

## Experience

### Backend Software Engineer, Fernbrook Logistics (fictional), 2022–2024 (~2 years)
- Implemented REST microservices in Java and Spring Boot for shipment tracking.
- Built a Python FastAPI service that exposed parcel-status search backed by Elasticsearch.
- Wrote SQL queries against PostgreSQL and cut a slow report query from 40 s to 3 s by
  adding a composite index (measured with EXPLAIN ANALYZE).
- Wrote Dockerfiles for three services; load-tested them with k6.
- Kubernetes: changed replica count and memory limits in the service's deployment YAML to fix
  load issues; the platform team applied the changes. (Defensibility note: no cluster
  administration.)
- CI/CD: triggered releases through the company's existing pipelines; the platform team owned
  them. (Defensibility note: no pipeline design.)
- Worked in Scrum: sprints, stand-ups, sprint planning.

## Projects
- **Docs-QA (RAG):** hybrid retrieval combining BM25 and dense sentence-transformers
  embeddings, merged with reciprocal rank fusion (RRF), stored in ChromaDB, served through
  FastAPI, deployed on Hugging Face Spaces. Evaluated on a 30-question set written by the
  candidate; hybrid beat dense-only on answer relevance on that set (relative result only).
- **Churn model:** scikit-learn gradient boosting on a public telecom dataset with pandas and
  numpy feature engineering; tracked experiments in MLflow.

## Skills
- Languages: Python, Java, SQL
- ML: scikit-learn, PyTorch, pandas, numpy, sentence-transformers, MLflow
- LLM and retrieval: RAG, BM25, RRF, ChromaDB, LangChain, Hugging Face
- Backend: FastAPI, Spring Boot, REST, microservices, Elasticsearch, PostgreSQL
- Tooling: Docker, Git, k6
- Practices: Scrum, code review, unit testing, JUnit, pytest
