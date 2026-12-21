# Controlled updates

## Installed operations

By default, `director-package-update.py update-preview` preserves the installed operations on every provider. To include every operation supported by the selected release and flavor, explicitly name each receiving project in `complete`. Use `director` for the Director service. A request can cover a subset of the projects in the release plan.

```json
{"projects":["product","pilot"],"complete":["director","product"]}
```

The example keeps the pilot selection. The preview and status show each proposed addition by provider, operation name and path. The approved operation ID and seal cover the full selection, including additions. Activation verifies the original approved selection during recovery. Rollback restores the previous owned installation. An unknown provider, unexpected path or unowned destination stops expansion. The selection grants no new provider, bridge, plugin or hidden installation.
