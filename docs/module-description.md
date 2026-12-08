# Module self-description (`static/description/mcp.json`)

Every Odoo module can tell MCP Server Multiplataform what it does and how to
operate it. The description is a small JSON file that the server merges with live
introspection (models, fields, buttons, actions) to build the tools and guidance an
AI client receives.

- **Modules without the file still work**: runtime discovery covers every installed
  module. The file makes a module *easy* to use, with the right vocabulary, states,
  workflows and cautions.
- **Standard modules** (Community, Enterprise) get curated descriptions shipped inside
  `mcp_server_multiplataform`; nobody edits Odoo's own code.
- **Custom modules** ship the file in their own `static/description/` directory.

## Location

```text
my_module/
├── __manifest__.py
└── static/
    └── description/
        ├── mcp.json     # this description (required)
        └── mcp.md       # optional narrative for the AI
```

`static/description/` is the directory Odoo already reserves for `icon.png` and
`index.html`. It is never bundled into web assets, so the file is not shipped to
browsers, and the Python server can read it through `ir.module.module`.

Do **not** place the file under `static/src/`: Odoo includes every JavaScript file
there in `web.assets_web`, where it would be downloaded and executed on every
backend page.

## Runtime priority

At runtime the Odoo module takes the first description it finds, in this order:

1. **Curated copy** shipped inside `mcp_server_multiplataform` itself:
   `data/module_descriptions/<module>.mcp.json` (the standard modules).
2. **Own file** of the module: `static/description/mcp.json` (custom modules).
3. **Auto-discovery** of the installed module from the registry (models, fields,
   states, form buttons, reports, groups) when it has no file; a module without a
   file is still described and operable.

The `module_describe` operation reports which one applied in `source` (`curated`,
`own`, `auto`).

## Validating

```bash
uv run odoo-mcp-multiplat validate-description path/to/my_module/static/description/mcp.json
```

Exit code `0` when the file is valid, `1` otherwise, with one line per problem. The
canonical schema is [`src/odoo_mcp_multiplat/schema/module-description-v1.json`](../src/odoo_mcp_multiplat/schema/module-description-v1.json)
(JSON Schema 2020-12); it ships inside the `odoo-mcp-multiplat` package so Odoo and
other consumers can read it without reimplementing the rules.

At runtime the Odoo module applies only a **light structural gate** (object,
`schema_version`, `module`, `summary`, list sections, model and action names,
workflow cross-references); a file that fails it is returned with `errors` and is
never registered. The full JSON Schema validation runs in the CLI and in CI, so
validate every file there before shipping it.

## Structure

| Field | Required | Content |
| --- | --- | --- |
| `schema_version` | yes | Always `1`. |
| `module` | yes | Technical module name. |
| `summary` | yes | One sentence, up to 300 characters. |
| `description` | no | Concepts, constraints and caveats for the AI. |
| `min_odoo_version` | no | `18.0` (default), `19.0` or `20.0`. |
| `depends` | no | Modules whose objects and actions this description relies on. |
| `tags` | no | Search keywords. |
| `business_objects` | no | Models the module owns or extends: `model`, `purpose`, `identifiers`, `key_fields` (`name`, `type`, `purpose`, `required`), `states` (`name`, `label`, `description`). |
| `workflows` | no | State machines: `name`, `model`, `state_field` (default `state`), `transitions` (`from` states, `action`, `to`, `description`). |
| `actions` | no | Callable operations: `name`, `description`, `method` (public method on the recordset), `model`, `parameters`, `preconditions`, `effects`, `idempotent`, `destructive`, `confirmation_required`. |
| `reports` | no | `ir.actions.report` entries: `name`, `report_ref` (XML id), `report_type` (`qweb-pdf`, `qweb-html`, `qweb-text`), `model`. |
| `integrations` | no | Related modules: `kind` (`edi`, `payment`, `shipping`, `connector`, `other`), `module`, `description`. |
| `permissions` | no | Groups the AI should know about: `name`, `xml_id`, `purpose`. |
| `examples` | no | Typical requests: `ask` (what the user says), `then` (ordered steps naming the actions). |

Parameter types: `integer`, `number`, `string`, `boolean`, `object`, `array`,
`date`, `datetime`, or `record_id` / `record_ids` (which must declare the target
`model`). Unknown properties are rejected, so typos fail fast.

## Cross-reference rules

Beyond the schema, a description must be internally consistent:

1. Every `workflows[].model` is declared in `business_objects`.
2. Every `transitions[].action` names a declared action.
3. When a business object declares `states`, every `from` and `to` state of its
   workflows is one of them.
4. An action that no workflow uses must declare its own `model`; workflow actions
   inherit the workflow model.
5. Action, workflow and business-object names are unique.
6. `record_id` / `record_ids` parameters declare their `model`.

Loading a valid file fills the defaults: missing list sections become `[]`, action
flags become `false`, `min_odoo_version` becomes `18.0`, and workflow actions get
their `model`.

## Writing a good description

- Describe what the module does for its users, not its implementation.
- Declare the states of the objects that have a lifecycle; AI clients use them to
  explain what can happen next and to refuse impossible transitions.
- Only expose **public** methods as actions (`action_*`, `button_*`). Names must be
  Python identifiers without a leading underscore.
- Mark actions that create accounting entries, send documents or delete data with
  `confirmation_required` and/or `destructive`; the server asks the user before
  running them.
- Write `preconditions` and `effects` as short checkable statements.
- Add two or three `examples` with the natural request and the steps, naming the
  actions. They are the fastest way for an AI to use the module correctly.

Reference examples: [`examples/account.mcp.json`](../examples/account.mcp.json)
(invoice lifecycle of the standard `account` module) and
[`examples/vet_appointment.mcp.json`](../examples/vet_appointment.mcp.json) (a
custom module).

## Drafting a description

An administrator holding the `admin` scope gets a draft with the `description_draft`
operation: it returns the auto-discovered description of any installed module, which
is a complete `mcp.json` skeleton (models, key fields, states, buttons, reports,
groups) to review, complete and commit as `static/description/mcp.json`. The draft
is never written into a module automatically.

Once a description is in place, `register_actions_from_description` registers its
`actions` in the Odoo action registry under the name `<module>_<action>` (for
instance `account_post`), so actions of two modules never collide. Calling a
registered action still needs an `action` permission line and runs with the rights
of the key's user. See [odoo-core.md](odoo-core.md).
