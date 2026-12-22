# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

The local administrator manages a Ukrainian-first text-to-speech installation, creates audiobooks, supervises synthesis jobs and checks the physical processing nodes. Telegram users submit their own speech jobs.

## Product Purpose

Turn books and everyday text into speech, using the available CPU, CUDA and RK3588 acceleration. The administration interface should make audiobook production and current jobs easy to operate while exposing device health.

## Operating Context

The service runs on a Jetson Nano coordinator with an Orange Pi CM5 worker and supports additional enrolled Linux devices. The administrator uses a laptop and phone to browse the book library, prepare and edit Studio projects, compare voices, monitor jobs, enroll devices and manage users and node availability.

## Capabilities and Constraints

- The Rust server owns authentication, SQLite persistence, job scheduling, HTTP APIs and Telegram delivery.
- Audiobook Studio supports chaptered projects, character and emotion direction, voice assignment, sound cues, rendering and M4B export.
- The book library crawls supported UABooks books with resumable pagination, local reading and Studio import.
- The voice sandbox compares installed synthesis engines and their measured outputs.
- Node management enrolls workers with one-time invitations, routes jobs according to engine capabilities, controls each queue and exposes synthesis, transcoding and storage telemetry for the cluster.

## Product Principles

- Prioritize audiobook production, active work and device health on the home screen.
- Give each resource and task a dedicated page, with clear inline operations and consistent list, edit and detail patterns.
- Use a common application shell and shared component vocabulary across pages.
- Support laptop and phone layouts with accessible controls and purposeful use of screen space.
