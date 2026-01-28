# Ad Trafficking Automation Agent - Presentation Speech

---

## Introduction

Good [morning/afternoon], everyone. Today I'd like to present our Ad Trafficking Automation Agent, a cloud-native solution designed to transform how advertising campaigns are processed and deployed.

---

## Project Purpose

The purpose of this project is to automate the end-to-end ad trafficking workflow, eliminating manual data entry and reducing human error in the advertising operations process. Previously, trafficking specialists had to manually extract campaign information from Excel files, validate against order management systems, create trafficking sheets, and manually update Google Ad Manager. Our solution automates this entire pipeline, reducing processing time from hours to seconds.

---

## Technical Description

The system is built on Google Cloud Platform using Vertex AI Agent Engine as the core orchestration layer. The architecture follows a Planner-Executor pattern with four sequential tools:

- **Tool A (Email Monitor)**: Monitors a dedicated Gmail inbox using Gmail Watch API and Pub/Sub for real-time email detection. It validates incoming emails and extracts Excel attachments containing line mapping and tag data.

- **Tool B (OMS Validation)**: Integrates with Boostr Order Management System via REST API to verify campaign existence and budget availability before processing.

- **Tool C (Sheet Generator)**: Parses Excel files using Pandas and generates standardized trafficking sheets with professional formatting.

- **Tool D (GAM Updater)**: Pushes the trafficking data to Google Ad Manager, creating orders, line items, and creatives programmatically.

The system implements a human-in-the-loop approval step between planning and execution phases, ensuring quality control while maintaining automation benefits. Cloud Functions handle event-driven triggers, and Google Cloud Storage persists workflow state across requests.

---

## Summary

In summary, the Ad Trafficking Agent is an intelligent automation system that:

- Processes insertion orders via email automatically
- Validates campaigns against OMS systems
- Generates standardized trafficking sheets
- Updates Google Ad Manager with zero manual intervention
- Includes approval workflow for quality assurance

The solution leverages modern cloud services including Vertex AI, Cloud Functions, Pub/Sub, Secret Manager, and integrates with critical advertising platforms. This automation significantly improves operational efficiency, reduces errors, and allows trafficking teams to focus on strategic work rather than repetitive data entry.

Thank you for your attention. I'm happy to answer any questions.
