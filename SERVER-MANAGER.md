# ORYON OS Server Manager requirements

Planning specification. These decisions supersede the shorter software lists in the UI concept images.

## Settings → Content providers

Support exactly two online content providers. Credentials belong to the signed-in user and apply across that user's servers. Local file import remains independent of online providers.

| Provider | Credential | Without credentials |
| --- | --- | --- |
| Modrinth | Optional personal access token | Keep public search and downloads available |
| CurseForge | User's own approved API key | Show setup guidance and keep Modrinth usable |

- Give each provider an independent masked field, setup link, Test connection, Save and Disconnect controls. Distinguish invalid credentials, offline status and rate limits.
- Store credentials in the local user keyring. Never bundle a shared key, send credentials to another provider or CDN, or include them in logs, diagnostics, server files or backups. Disconnect removes the local secret.
- In Content, show the source, filter by Minecraft version, loader and server-side compatibility, and list required dependencies before installing. Respect author restrictions. If an authorized download is unavailable, explain why and offer an official project link where available.
- Confirm CurseForge permits the proposed user-key workflow before public release. A key does not override author restrictions.

## New Server and Server → Software

Use the same complete Java catalog in both views. Keep Bedrock separate.

| Group | Java choices |
| --- | --- |
| Mod loaders | Forge, NeoForge, Fabric, Quilt |
| Plugin servers | CraftBukkit, Spigot, Paper, Purpur, Folia |
| Official releases | Vanilla |
| Development builds | Snapshots |

Show all 11 choices independently. Offer version and build selection, required Java runtime, and an explanation when a build is unavailable. Keep snapshots opt-in. Preview compatibility changes and offer a backup before changing existing software.

## Acceptance checks

- A fresh install can browse public Modrinth content without entering a key.
- Linking, testing or removing one credential leaves the other provider unchanged.
- An unavailable file or dependency cannot be reported as successfully installed.
- Both Java selectors expose all 11 choices, including CraftBukkit and Spigot separately. Test installation, first launch and graceful stop for each before marking it supported.
