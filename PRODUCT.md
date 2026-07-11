# Product

## Register

product

## Users

People using a Mac or desktop browser who regularly save short online videos for personal, permitted offline use. They usually discover a video in another browser tab and want to queue the link without returning to a terminal.

## Product Purpose

VideoDL turns the existing `videodl -i` workflow into a local application. It accepts one or more links, runs downloads in isolated background processes, keeps task state across refreshes, and provides direct access to completed files and their Finder locations.

## Brand Personality

Direct, calm, dependable. The interface should feel like a focused macOS utility: ready immediately, honest about state, and quiet when no attention is required.

## Anti-references

- Marketing-style dashboards with oversized hero copy or feature cards.
- Dark glassmorphism, decorative gradients, and animated background effects.
- Fake precision such as invented percentages when the downloader exposes no structured progress.
- Terminal-themed interfaces that preserve the friction this application is meant to remove.

## Design Principles

- Put the paste-and-queue action first.
- Report only states the downloader can verify.
- Keep completed files one action away.
- Preserve user files and isolate every background task.
- Make failure recovery visible at the row where it occurred.

## Accessibility & Inclusion

Target WCAG 2.1 AA. Every action is keyboard accessible, status is communicated with text as well as color, focus is always visible, touch targets reach 44 px on mobile, and motion respects `prefers-reduced-motion`.
