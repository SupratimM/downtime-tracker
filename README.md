# Downtime Tracker 📊
> QA Utility for Monitoring and Tracking System Downtimes

A desktop GUI utility built to record, track, and analyze system downtime events. It queries live downtime ticket progress from JIRA, tracks outage durations, and visualizes overall availability metrics.

---

## 👁️ UI Preview
![Downtime Tracker UI](ui_preview.png)

---

## ✨ Features
* **Live Outage Logging:** Record start, end, and duration times of environments downtime events.
* **Jira Sync Integration:** Directly sync outages with JIRA tickets to link tickets to respective downtimes.
* **Jira Status Mappings:** Configurable status rules configured in `jira_status_config.json`.
* **Downtime Summaries:** Automated metrics calculation (outage frequency, MTTR - Mean Time to Repair).

---

## 📋 Running the App
* Run the Python script directly:
  ```bash
  python downtime_tracker_utility.py
  ```
* Or run the compiled Windows binary:
  ```text
  downtime_tracker_utility.exe
  ```
