# ADR-007: Host WireGuard Hub

**Status:** Retired on 2026-12-23

**Date:** 2026-10-15

## Decision

Run a WireGuard hub on the VPS host so a workstation and a laptop could reach each other without opening ports at home. It lived outside k3s, with its own systemd unit, firewall table and jump user.

## Why it was retired

It was not used day to day, and it kept a public UDP port, a private key, a Linux user and three host scripts alive for nothing. Everything that needs remote access is now an HTTPS host behind Traefik, or plain SSH to the VPS.

## What was removed

- Host: `wg0`, `/etc/wireguard`, the peer isolation firewall and its unit, the `wgjump` user with its `sshd` rule, and the `wireguard-tools` package.
- Repository: the install, peer and jump scripts, their tests, the client examples, the operations guide, and the design spec and plan. Git history keeps them.

The `net.ipv4.ip_forward=1` setting stayed, because k3s and Docker need it. It is now in `/etc/sysctl.d/90-ip-forwarding.conf`.
