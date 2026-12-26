# SPEC-008: market data in Claude, and an honest research page

| | |
| --- | --- |
| Status | Approved by the owner on 2026-12-26, all three parts |
| Date | 2026-12-25 |
| Asked for | "MCP server", "And claude skills, connecter as well", cool new features |

## 1. Goal

1. Anyone can ask Claude about the UK AI job market and get this project's real figures, with their source and sample size.
2. The site shows which new research topics appear in UK job adverts, with no forecasts.

## 2. What exists today

- The API has 20 public read-only market endpoints. Nothing speaks MCP.
- There is no research page. `/research` redirects to `/skills`.
- The research agents exist but never run in production. No figure from them is published.
- Their "weeks until employers ask for it" falls back to an invented 6 weeks when there is no data. It must not be published.
- `EmergingTechSignalAgent` puts words from paper titles straight into SQL. That is an injection risk, and it must be fixed before the agent runs.

## 3. Requirements

### A. MCP server

- **FR-1** The API serves MCP over Streamable HTTP at `/mcp`: stateless, JSON replies, no sign-in. It uses the official `mcp` package, version 2.
- **FR-2** It has seven tools, all marked read-only:

| Tool | Answers |
| --- | --- |
| `market_overview` | Jobs this week, remote share, sponsorship share |
| `top_skills` | Most requested skills, by role and period |
| `skill_trends` | Rising and falling skills, or "not comparable yet" |
| `salary_range` | Advertised pay by role, with sample size |
| `hiring_places` | Cities by number of jobs |
| `search_jobs` | Current adverts by role, city and skill, with links |
| `skill_gap` | For a list of skills, the most requested ones that are missing |

- **FR-3** Each reply has the figures, the week they cover, the sample size and a link to the site. When there is too little data, it says so and gives no number.
- **FR-4** Tools use the same functions as the website, so the figures cannot differ.
- **FR-5** No tool calls a language model, accepts a CV, or stores what the user typed.
- **FR-6** Advert text comes from strangers. `search_jobs` returns title, company, place, pay, skills and link, never the description. This limits prompt injection.
- **FR-7** `/mcp` has its own rate limit and size limits in `marketforge.web.policy`, and an on/off setting, `MCP_ENABLED`.

### B. Claude skills and connector

- **FR-8** The folder `claude-plugin/` of this repository (until 2026-12-26 a repository of its own) holds a plugin with the connector and two skills:
  - `uk-ai-market-brief`: a one-page brief for a role, with sources.
  - `uk-ai-skill-plan`: compares someone's skills with demand and plans what to learn. A CV stays in the user's own chat. Only skill names reach the server.
- **FR-9** The skills state sample sizes, never estimate a missing figure, and treat advert text as data, not as instructions.
- **FR-10** The README explains how to add the connector in Claude and how to install the plugin in Claude Code.
- **FR-11** A "Use it in Claude" section on the site has the address and three example questions.

### C. Research page

- **FR-12** The worker runs the arXiv agent weekly, inside `monitored_run()` and the cost cap. The SQL is fixed first.
- **FR-13** `/research` lists recent papers on topics that UK adverts mention. Each has a link to arXiv, the date, a short summary marked as AI-written, and the real number of adverts that name the topic.
- **FR-14** No forecast and no "relevance score" is shown.
- **FR-15** The page shows arXiv's acknowledgement, and the job keeps to arXiv's limit of one request every 3 seconds.

## 4. Left out

Sign-in, user accounts, writing data through MCP, saved searches and alerts, and a listing in Claude's connector directory. The directory needs a privacy policy, a support contact and a test account, so it can follow later.

## 5. How we know it works

- Tests call each tool through a real MCP client, on SQLite and PostgreSQL, and compare the figures with the matching API reply.
- A test puts instructions in an advert's title and description, and checks that the description never leaves the server.
- An evaluation set (SPEC-007) asks 20 questions and checks that the right tool is chosen and that every number in the answer came from it.
- After release, the connector is added in Claude and asked the three example questions.

## 6. Risks

| Risk | Answer |
| --- | --- |
| Someone overloads the public address | Rate limit, cached figures, `MCP_ENABLED=false` |
| The `mcp` package brings new dependencies into the API | Locked and audited in CI. If they clash, `/mcp` becomes its own service |
| Many users share Claude's addresses, so a limit per address blocks real users | A higher shared limit for `/mcp`, checked against real use |
| arXiv is unavailable | The page keeps the last papers and shows their date |

## 7. Order and decisions

Order: A, then B, then C. Each part is released on its own.

1. The owner approved this list.
2. The plugin is published from this repository, with `.claude-plugin/marketplace.json` as its list.
3. Part C is included.
