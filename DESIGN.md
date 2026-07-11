# Design System

## Overview

VideoDL uses a restrained daylight workbench theme for a local desktop utility. The composition is a compact header, an unframed input band, and a dense task table. Decoration is limited to content and state.

## Color Palette

- Background: `oklch(1 0 0)`
- Surface: `oklch(0.975 0.006 60)`
- Strong surface: `oklch(0.945 0.009 60)`
- Ink: `oklch(0.21 0.018 55)`
- Muted ink: `oklch(0.52 0.014 55)`
- Primary honey: `oklch(0.5 0.14 60)`
- Information blue: `oklch(0.5 0.13 245)`
- Success green: `oklch(0.48 0.11 150)`
- Error red: `oklch(0.52 0.17 25)`

The primary color is reserved for the submit action and brand mark. Status colors never carry meaning without an icon and label.

## Typography

Use the native system stack: SF Pro on macOS, Segoe UI on Windows, and PingFang SC or Microsoft YaHei for Chinese text. Product type is fixed rather than viewport-scaled: 24 px page title, 18 px section heading, 14 px body, and 12-13 px metadata.

## Components

- Buttons use 6 px radii, stable 36-44 px heights, Lucide-style line icons, and visible focus rings.
- The URL textarea has a persistent label, link icon, clipboard action, and inline validation.
- Filters use a compact segmented control with text and counts.
- Task rows use a semantic list/table hybrid with media, status, file facts, and actions.
- Active tasks use an indeterminate bar because the upstream library has no reliable Web progress callback.
- Errors stay inline beneath their task. Toasts only acknowledge transient actions.

## Layout

The content width is capped at 1120 px. Desktop rows use four fixed-purpose grid tracks. Below 720 px, each row becomes a vertical task item with full-width actions and 44 px touch targets. Long titles and file names wrap or truncate without changing control dimensions.

## Motion

Motion communicates state only: loader rotation, indeterminate download movement, refresh feedback, and short toast entry. All motion is reduced to an instant transition under `prefers-reduced-motion`.
