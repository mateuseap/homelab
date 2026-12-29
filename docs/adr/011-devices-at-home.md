# ADR-011: Devices at home

**Status:** Accepted

**Date:** 2026-12-28

## Context

Core should suspend and wake a notebook that is at home, behind a router that accepts no connection from outside. A sleeping computer only hears its own network, so something at home has to call it.

## Decision

The devices ask, and nobody calls them. `ops` gets a third door, `/api/devices/next`, with one token for each device. The notebook takes the order to suspend, and an ESP32 that is always on takes the order to wake it and sends the Wake-on-LAN packet. The answer carries no command: each device knows the only thing it does.

## Alternatives

- **An MQTT broker:** one more service to publish, update and protect, for two devices and two orders.
- **A VPN to home:** the hub of [ADR-007](007-host-wireguard-hub.md) was retired for being a key and a port alive for nothing. It would open the whole network to do one thing.
- **A port open in the router:** anyone could knock on it.
- **The vendor cloud of a smart plug:** cuts the power, which is not a suspend. It may come later for charging and for measuring energy.

## Consequences

- An order takes up to five seconds to reach the ESP32.
- Core cannot tell a sleep that it did not ask for from an empty battery or a trip. It says "not answering", and offers to wake it all the same.

## Update, 2026-12-29: the hardware of the notebook

The owner asked to follow CPU, graphics, memory, battery and the cost of the local model from Core. The notebook already had a line here, so it uses it:

- One more path of the same door, `POST /api/devices/report`, that only the token of the notebook opens. The answer is again a yes or a no: somebody is looking, or nobody is, and it only changes how often the notebook speaks (3 or 20 seconds).
- **One reader and one history.** Halden, on the notebook, reads the hardware and keeps the series. `ops` shows the last report and saves it every few minutes, so that Core knows how the notebook was before it slept. Nothing goes to Prometheus: it would be a second history of the same thing, with holes at every sleep.
- The report has numbers, names of programs and of agents. It has no title of a session, no folder, no command and no address.
