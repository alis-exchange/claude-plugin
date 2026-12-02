# Maintaining the plugin

The README is the plugin's long description in Claude's directory, so what only the team needs lives here.

## What the scripts depend on

They need these on the platform's side:

- `alis.os.gateway.v1`: `NeuronsService.GeneratePackageScripts` and `BlocksService.CreateBlock`, beside the methods it already has.
- `alis.os.mcp.v2`: `connect` making its code for the app "Claude", for the API.
- `alis.os.iam.v2`: the connector's address among those a client that identifies itself may sign in to.
- The git host accepting an API token that carries `build:write`.

