# Decisions

Each decision has the reason and what we gave up. Newest work is described step by step in [progress.md](progress.md).

## 1. One Elasticsearch node, no cluster
- **Decision:** a single node in Docker on this machine.
- **Why:** you asked for no distributed setup, there is only one machine, and it has 5.3 GB of memory.
- **Cost:** week 6 of the course slide ("Distributed ES, multiple machines") is not done. If the node stops, there is no copy of the data to take over. All of it can be loaded again from files.

## 2. The app writes log files; Filebeat sends them
- **Decision:** the app never talks to Elasticsearch. It writes JSON lines, and Filebeat reads them.
- **Why:** the app keeps working when Elasticsearch is stopped, and nothing is lost. This was tested (step 8 in progress.md).
- **Cost:** one more container.

## 3. SQLite for accounts, saved forecasts and retraining requests
- **Decision:** a small database file in the app, not Elasticsearch and not a database server.
- **Why:** accounts and approvals need safe updates ("approve only if it is still waiting"), which Elasticsearch is not made for.
- **Cost:** it suits one machine. Several app servers would need a real database such as PostgreSQL.

## 4. Kaggle file until 31 August 2026, portal after that
- **Decision:** the crimes come from the week 2 file `crimes_clean.parquet`, plus the Chicago portal from 1 September 2026.
- **Why:** the week 2 file is already cleaned and gives exactly the 3,260,027 rows of the report. The portal adds the new months.
- **Cost:** corrections made by the police after 11 November to older crimes are not included.

## 5. Areas on the map, not addresses
- **Decision:** the map colours the 77 community areas. Single crimes are never shown as points.
- **Why:** the project guide says to present results at area level and never to look for exact addresses.

## 6. Usage tracking with account numbers only
- **Decision:** an event stores an account number, the organization, the role and what was opened. No names, no IP addresses. Only a fixed list of events is accepted. Logs are deleted after 30 days.
- **Why:** it answers "what do customers use?" without storing personal details. The app tells users about it.

## 7. The website is the customer's product, Kibana is our team's tool
- **Decision:** customers use the website. Kibana is internal: usage of the app, health of the model, analysis of crimes.
- **Why:** the website answers the customer's questions. The usage dashboard is about the customers, so it is not for them.
- **The `customer` account in Kibana** is kept as a demonstration of access rights. It is read-only and sees crimes, forecasts, errors per year and areas, but no usage, logs or model metrics.
- **Changed on 27 December 2026:** this account was first presented as a dashboard for customers.

## 8. Alert rules
- **Decision:** alert when the 28-day error is above 2.65, or when the simple 28-day average is better than the model.
- **Why:** 2.65 is 10% above the normal error (2.41). The second rule matters because the simple average is almost as good as the model: if it wins, the model adds nothing.
- **Cost:** the two are so close that the second rule can start an alert by chance. That is why it only creates a request, at most one every 14 days.

## 9. Retraining needs two human decisions
- **Decision:** one approval to train, a second one to use the new model. Old models are kept.
- **Why:** you chose approval. The second step makes sure somebody looks at the comparison before customers get the new model.

## 10. Training on Kaggle, not on this machine
- **Decision:** the worker sends the training table to a **private** Kaggle dataset and runs Spark in a **private** notebook with your token.
- **Why:** Java and Spark are not installed here, and the disk had only about 6 GB free after the Elastic images.
- **Cost:** training needs internet and a valid Kaggle token.

## 11. The last 61 days are never used for training
- **Decision:** they are kept out, and both models are compared on them.
- **Why:** new records are still being corrected, and it gives days that neither model has seen.

## 12. Forecast up to 45 days after the latest data
- **Decision:** the limit went from 30 to 45 days.
- **Why:** the data is 7 to 10 days late, so 45 days are needed to cover a full month from today. The error grows only a little with distance.

## 13. Design: Chicago at night
- **Decision:** the app shows the city in 3D. Each area rises and gets brighter with more predicted crimes, and a play button runs the coming month. Kibana uses the same night colours.
- **Why:** you asked for a premium, animated product. The app can do this; Kibana allows colours and layout but few animations, so it stays the analysis tool.
- **Details:** the headline typeface is Big Shoulders, made for the city of Chicago. Movement always means something: heights change with the numbers, rows slide to their new rank. People who turn off animations in their system get none.
- **Cost:** the map needs internet (map tiles, fonts and two libraries) and a browser with WebGL. Area heights are exact, but tall areas can hide small ones behind them, so the list and the tooltip always give the number.

## 14. Differences under 1% do not decide
- **Decision:** when the new model is less than 1% better or worse, the page says that there is no need to switch.
- **Why:** it is the same rule as in week 2. The first version said "use the new model" for a gain of 0.19%, which was misleading.

## 15. Test traffic is marked
- **Decision:** the demo traffic comes from bot accounts, and each of their events has `synthetic: true`.
- **Why:** invented usage must never look like real customers. A filter on the dashboard hides it.

## 16. Report in French, same model as the microservices report
- **Decision:** a LaTeX report in French, built like `agentbazaar/report`: cover, summary, linked chapters, needs checked at the end, glossary, commands, sources. It covers the whole project, weeks 2 to 7.
- **Why:** you pointed to that report, and your two latest course reports are in French.
- **Cost:** the first draft in English was replaced. The names and the class are set at the top of `report/latex/preambule.tex`; empty fields are not printed.

## 17. Website on Vercel, open to everybody
- **Decision:** visitors see the forecast without an account. Only administrators sign in, to approve a training or change the model.
- **Why:** you want anyone to see it. Without the second rule, any visitor could start trainings or change the model.
- **Details:** visitors are not recorded as app users. The host still keeps its normal technical logs.

- **Updates:** the GitHub repository is linked to Vercel, so each push to `main` publishes the website. Data and model changes need no push: they go through the database.

## 18. Elasticsearch is not hosted
- **Decision:** Elasticsearch and Kibana stay on the local machine.
- **Why:** neither the website nor the retraining reads from them. They hold logs and dashboards. Hosting them would add a paid server and change nothing on the website.
- **Cost:** the usage of the public website does not appear in Kibana.

## 19. GitHub Actions as online worker
- **Decision:** a job starts every hour. It first asks the website if there is work and stops after a few seconds if not.
- **Why:** Vercel cannot run a program all the time. This is free and uses the same Python code as the local worker.
- **Cost:** an approved training starts within about an hour, not at once. GitHub also stops scheduled jobs in a public repository after 60 days without activity; they are switched on again on the Actions page.

## 20. Results are computed once and saved
- **Decision:** the job saves the finished forecast in the database, and the website only reads it.
- **Why:** computing it takes about 9 seconds here. A visitor would wait that long each time Vercel starts a new copy of the site.

## 21. What is in the repository
- **Decision:** public repository, without the report, the secrets, the raw data and the Spark folders (47 MB each).
- **Why:** you asked for this for the report and the visibility. The compact model and the daily counts (0.5 MB) are enough to run and retrain.
- **Safety:** the database address and the Kaggle token are encrypted GitHub secrets. The job runs only on a schedule or when the owner starts it, so a copy of the repository cannot read them.

## 22. Only numbers that exist
- **Decision:** the site shows the model's prediction as one number, without a "between 21 and 37" range.
- **Why:** you asked not to invent anything, and the model gives one number per area and no range.
- **What is shown instead:** "usual" and "busy hours" come from reported crimes only, and the page says so.

## 23. Reports at exactly midnight are left out of the busy hours
- **Decision:** crimes filed at exactly 00:00 are not counted in the hours. They still count everywhere else.
- **Why:** they were 8,190 of the 15,206 crimes between midnight and 1 am, against 7,631 for the whole next hour. An unknown time is often recorded as midnight, and it would look like a false peak.

## 24. Show a button only when it works
- **Decision:** *Really reported* and *Model error* appear only on past days.
- **Why:** a greyed button raises a question without answering it. The switch to past days says where the real counts are, and until which day they are known.
- **Cost:** a visitor who never opens past days does not see these two views. The third tip points to them.
