---
# ==============================================================================
# VERIFIED PROFILE HEADER (Template — copy to data/experience_bank.md & edit)
# Used verbatim by src/render_docx.py — never modified or invented by the LLM.
# For PUBLIC GitHub repos: keep data/experience_bank.md gitignored and paste
# its contents into the GitHub Actions secret `EXPERIENCE_BANK_MD`.
# ==============================================================================
name: Jane Doe
default_location: Pune, India
phone: "+91-90000-00000"
email: jane.doe@example.com
linkedin_label: linkedin.com/in/janedoe
linkedin_url: https://www.linkedin.com/in/janedoe/
github_label: github.com/janedoe
github_url: https://github.com/janedoe
portfolio_label: janedoe.dev
portfolio_url: https://janedoe.dev

education:
  - degree_bold: e-Postgraduate Diploma
    degree_rest: ", Computer Science and Artificial Intelligence"
    institution: Example Institute of Technology
    dates: Sep 2025 – Sep 2026
    gpa: ""
  - degree_bold: Bachelor of Technology
    degree_rest: ", Computer Engineering"
    institution: Example Engineering College, Pune
    dates: Dec 2021 – May 2025
    gpa: "GPA: 9.10"

achievements:
  - label: "Research Publications:"
    text: "Published peer-reviewed research on deep learning text extraction and transformer-based summarization."
  - label: "Leadership:"
    text: "Student Developer Club Lead, mentoring a team of 10 engineering peers."
---

# Verified Experience Bank — Template

> **INSTRUCTIONS:** Copy this file to `data/experience_bank.md` and replace with your verified facts.
> The LLM tailor (`src/tailor.py`) is strictly instructed to ONLY use facts, tools, metrics, scopes,
> and timelines documented here — never fabricating unlisted skills or numbers.

## Core Positioning & Target Roles
- **Base Location:** Pune, India (Open to Bengaluru, Hyderabad, Pune, Mumbai, and Remote roles)
- **Baseline Summary:** Software Engineer with hands-on experience in full-stack development, cloud infrastructure, AI enablement, and CI/CD automation.

---

## Experience

### Role 1 (Current Full-Time — 5 tailored bullets)
- **ID:** `current_role`
- **Title:** Software Engineer
- **Company:** Example Corp
- **Subtitle:** DataPlatform: partner-intelligence platform | Node.js, React, GitLab CI/CD, AWS S3
- **Location:** Pune, India
- **Dates:** Jul 2025 – Present
- **Verified Facts & Achievements:**
  - Cut data ingestion runtime by 70% and peak memory by 90% by replacing headless browser automation with lightweight HTTP requests and HTML parsing.
  - Designed union-find entity resolution over website domains and normalized names, merging 13,000+ directory listings into unified company profiles with explainable lead scoring.
  - Hardened the Node.js pipeline with change tracking, anomaly guards blocking >50% volume drops, exponential backoff retries, and automated CI health telemetry.
  - Restored 2 broken third-party integrations by migrating to public REST APIs and fixing silent field-parsing regressions.
  - Built an MCP server with 5 read-only tools enabling natural-language queries over structured partner data plus a weekly Slack digest.

### Role 2 (Internship — 4 tailored bullets)
- **ID:** `internship_role`
- **Title:** Software Engineering Intern
- **Company:** Example Corp
- **Subtitle:**
- **Location:** Pune, India
- **Dates:** Jan 2025 – Jun 2025
- **Verified Facts & Achievements:**
  - Built a Node.js scraping and aggregation platform using Playwright, REST APIs, and parallel worker threads across 8 partner directories.
  - Developed a React + Vite + Tailwind dashboard with directory filters, Excel export, and LLM-generated partner summaries via an internal AI API.
  - Automated scheduled data refreshes with a GitLab CI/CD pipeline publishing processed datasets and static assets to AWS S3.
  - Co-developed a hackathon Chrome extension integrating an AI-driven agenda generator that reduced meeting scheduling time by 50%.

---

## Projects (Tailor selects best 2 verified projects per JD)

### Project 1
- **ID:** `proj_github_triage_agent`
- **Name:** Autonomous GitHub Issue Triage Agent
- **Tech Stack:** Python, Claude API, MCP, Langfuse, ChromaDB
- **Link Label:**
- **Link URL:**
- **Dates:**
- **Verified Facts & Achievements:**
  - Built an LLM agent using a custom ReAct loop and function calling to triage GitHub issues and propose code fixes, cutting average triage time from 20 minutes to under 3 minutes.
  - Developed 2 MCP servers exposing web search, SQL, sandboxed code execution, and file tools with vector-store memory and human-in-the-loop approval for write actions.
  - Instrumented every agent step with Langfuse tracing and a 50-task eval suite, raising task success from 58% to 84% while reducing cost per task by 35%.

### Project 2
- **ID:** `proj_mealify`
- **Name:** Mealify - GenAI Meal Planning Platform
- **Tech Stack:** Express.js, React.js, MongoDB, Gemini API, Tailwind CSS
- **Link Label:**
- **Link URL:**
- **Dates:**
- **Verified Facts & Achievements:**
  - Architected Express.js REST APIs integrating the Google Gemini API with secure environment-based key management to generate personalized meal plans.
  - Implemented secure user authentication middleware with Express.js and MongoDB for reliable session management and data persistence.

---

## Verified Skills Inventory (Subset & reorder into 4 tight rows — NEVER add unlisted tools)
- **AI & GenAI:** AI Agents, MCP, Claude API, Gemini API, Langfuse, ChromaDB, Function Calling, ReAct, LLM Evaluation
- **Languages:** Python, C++, Java, JavaScript, SQL
- **Backend & Databases:** Node.js, Express.js, REST APIs, Microservices, PostgreSQL, MongoDB, Playwright, Cheerio
- **DevOps & Cloud:** AWS (Lambda, S3), Docker, Kubernetes, GitLab CI/CD, n8n
- **Frontend:** React.js, Vite, Tailwind CSS
