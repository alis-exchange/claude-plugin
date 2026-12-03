# Maintaining the plugin

The README is the plugin's long description in Claude's directory, so what only the team needs lives here.

## What the scripts depend on

They need these on the platform's side:

- `alis.os.gateway.v1`: `NeuronsService.GeneratePackageScripts`, `BlocksService.CreateBlock`, and for `invoke.py` `NeuronsService.ViewNeuronDescriptors` and `NeuronsService.CallNeuronMethod`, beside the methods it already has.
- `alis.os.iam.v2`, for `connect.py`: device sign-in switched on (`DEVICE_AUTHORIZATION_ENABLED`), and the app "Claude" of each environment allowed to use it (the switch on the app's page in the identity console). The app's client ids, Production's and Development's, are in `_alisx.py` (`CLIENT_IDS`); the app needs the scopes `build:read` and `build:write`.
- `alis.os.iam.v2`, for the connector: the connector's address among those a client that identifies itself may sign in to.
- Nothing of the connector's (`alis.os.mcp.v3`): the scripts and the connector share no sign-in. The skills name the connector's tools (`define_service`, `get_operation`, `upload_artifact` and the rest): a renamed tool is a change to `skills/*/SKILL.md` and `skills/dbd/references/alis-commands.md`.
- The git host accepting an API token that carries `build:write`.

