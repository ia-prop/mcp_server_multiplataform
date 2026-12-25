# Odoo core (`mcp_server_multiplataform`)

The Odoo module gives an AI client one audited, scoped JSON entry point into a database:
`POST /mcp_multiplat/call`. **Identity is an Odoo API key** sent as `Authorization: Bearer
<key>`. **What the key may do** is declared by its `mcp.key.policy` (scopes) and by the
`mcp.permission` lines (model × operation). **Every operation runs as the user of the key**
(`su=False`), so the Odoo access rights and record rules of that user apply unchanged.
**Every request that reaches the controller writes one `mcp.audit.log` entry.**

Known limits, stated plainly:

- On Odoo 18 and 19 the wizard creates a *global* Odoo API key: the policy restricts only
  `/mcp_multiplat/call`, and the same token also works on the XML-RPC/JSON-RPC routes with
  the full rights of its user. On 20 the key carries the `mcp_multiplat` scope and the
  route accepts only keys with it (`mcp_compat.py`).
- A key without an active policy is denied (`no_policy`, 403). The raw key is shown once,
  in the wizard; the policy keeps no copy (Odoo stores a hash, which `mcp_key_policy.py`
  verifies with the crypt context of `base`).
- The existence of an action is answered (`not_found`, 404) before the scope check, and
  the existence of a model before the permission check: a key with a policy can tell
  whether an action name exists even without the scope, and whether a model exists with
  the scope but without a permission line on it.
- Requests rejected by Odoo's bearer authentication (401) never reach the controller and
  are not audited. Wrong keyword arguments for an action surface as `unexpected_error`
  (500).

## Setup

1. **Install the module** (depends on `base` only). It creates the category *MCP Server*
   with two groups (`security/security.xml`): *MCP User* (`group_mcp_user`, implies
   *Internal User*) and *MCP Administrator* (`group_mcp_admin`, implies *MCP User* and
   `base.group_erp_manager`). *MCP › Keys* and *MCP › New Key* are for every MCP User;
   *Permissions*, *Actions* and *Audit Log* for administrators.
2. **Create a key**: as the future key owner, open *MCP › New Key*, set a name, the scopes
   and an expiration date, press *Generate Key*. The wizard (`mcp_key_wizard.py`) creates
   the Odoo API key of the current user and its policy in one step and shows the raw key
   once: copy it, the policy never displays it again. Defaults: the `read` scope and an
   expiration of `min(30 days, the longest duration the user's groups allow)` minus five
   minutes; at least one scope is required. From *MCP › Keys* you can also attach a policy
   to one of your own existing API keys.
3. **Attach scopes**: `read`, `write`, `billing` and `admin` ship in `data/mcp_scopes.xml`.
   The generic operations check only `read` and `write`; `billing` and `admin` matter for
   actions registered with one of them.
4. **Define permission lines** (*MCP › Permissions*, administrators): model, operation
   (`read`, `create`, `write`, `unlink`, `action`), an optional action (only on `action`
   lines, same model) and an optional policy: without a policy the line applies to every
   MCP key, with one only to that key. An `action` line without an action allows every
   action of the model.
5. **Register actions** (*MCP › Actions*, administrators): name and method (lowercase
   identifiers such as `archive_partner` / `action_archive`), model, the scope the key
   needs, and the flags `confirmation_required`, `destructive` and `idempotent`, reported
   by `capabilities`. `source` tells manual entries from generated ones. Actions can
   also be registered from a module description with the `admin`-scope operation
   `register_actions_from_description` (see *Module descriptions at runtime*): they are
   named `<module>_<action>` and get the `write` scope.

Duplicate scope codes, action names, a second policy on one key or an identical permission
line raise a readable `ValidationError` from `mcp.constraint.mixin` (`mcp_abstract.py`);
there is no SQL constraint behind the check.

Who sees what (`security/security.xml`, `security/ir.model.access.csv`): an MCP User reads
scopes and actions, manages the policies of **their own keys** and reads the global
permission lines and those of their own keys; an MCP Administrator manages scopes,
permission lines and actions and **reads the audit log** (read-only ACL). Wizard records
are visible to their creator only, because they hold the raw key.

## The endpoint

`POST /mcp_multiplat/call` takes a JSON object with an `operation` (`controllers/main.py`;
`csrf=False`). The body may hold at most 1 MiB (1048576 bytes, `MAX_BODY_BYTES`), measured
on the announced `Content-Length` or on the body itself; a larger one answers
`payload_too_large` (413). A body that is not a JSON object answers `invalid_request`
(400). Every answer is JSON and carries the `request_id` of the audit entry; `details` is
optional and today `confirmation_required` and a refused registration send it.

```json
{"ok": true, "result": ..., "request_id": "..."}
{"ok": false, "error": {"code": "...", "message": "...", "details": {...}}, "request_id": "..."}
```

### Operations

`mcp_executor.py` checks, in this order: the operation name, the parameter types, the
existence of the action (`call_action`), the scope, the existence of the model, the
permission line, then runs the operation inside a savepoint. The module operations of
the second half of the table have no model and no permission line: after the scope they
look the module up (`not_found` when it is unknown or not installed) and run.

| Operation | Scope | Permission line | Parameters (defaults) | Result |
| --- | --- | --- | --- | --- |
| `capabilities` | any one | none | – | `user`, `scopes`, `permissions`, `actions`, `limits` |
| `search_read` | `read` | `read` | `model`, `domain` (`[]`), `fields` (`[]`: all fields), `limit`, `offset` (0), `order` | `records`, `total`, `limit`, `offset` |
| `read` | `read` | `read` | `model`, `ids` (`[]`), `fields` (`[]`) | `records`, `missing` |
| `count` | `read` | `read` | `model`, `domain` (`[]`) | `count` |
| `create` | `write` | `create` | `model`, `values`, `fields` (optional) | `id`, `record` (only with `fields`) |
| `write` | `write` | `write` | `model`, `ids`, `values` | `updated` |
| `unlink` | `write` | `unlink` | `model`, `ids` | `deleted` |
| `call_action` | the action's | `action` on the action's model | `action`, `ids` (`[]`), `kwargs` (`{}`), `confirmed` | `result`, `ids` |
| `modules_list` | `read` | none | `query` (optional) | `modules`: `name`, `shortdesc`, `state`, `description_source`, `models`, `actions` |
| `module_describe` | `read` | none | `module` | `module`, `source`, `description`, `errors`, `registered_actions` |
| `capability_find` | `read` | none | `query`, `limit` (10, capped at `max_limit`) | `matches`: `module`, `score`, `summary`, `source`, `matched` |
| `description_draft` | `admin` | none | `module` | `module`, `draft`, `hint` |
| `register_actions_from_description` | `admin` | none | `module`, `overwrite` (`false`) | `created`, `updated`, `skipped`, `invalid` (`name`, `reason`) |
| `invoice_create_draft` | `billing` | none | `partner_id`, `move_type` (`out_invoice`), `lines`, `invoice_date`, `invoice_date_due`, `ref` | `id`, `name`, `amount_untaxed`, `amount_total`, `lines_count` |
| `invoice_review` | `read` | none | `invoice_id` | `invoice_id`, `name`, `state`, `can_post`, `blocking_issues`, `warnings`, `checks`, `totals` |
| `invoice_post` | `billing` | none | `invoice_id`, `dry_run` (`false`), `idempotency_key` | `id`, `name`, `state`, `amount_total`, `amount_residual` |
| `invoice_status` | `read` | none | `invoice_id` | `id`, `name`, `state`, `payment_state`, `amount_total`, `has_pdf`, `payment_ids` |
| `invoice_pdf` | `read` | none | `invoice_id` | `invoice_id`, `name`, `filename`, `content_base64`, `file_size` |
| `invoice_send` | `billing` | none | `invoice_id`, `email_to`, `subject` | `invoice_id`, `name`, `sent`, `message_id`, `email_to` |
| `invoice_register_payment` | `billing` | none | `invoice_id`, `amount`, `journal_id`, `payment_date`, `memo` | `invoice_id`, `payment_state`, `amount_residual` |
| `invoice_reverse` | `billing` | none | `invoice_id`, `reason`, `date`, `journal_id` | `credit_note_id`, `name`, `move_type`, `state`, `reversed_move_id` |
| `invoice_edi_supported` | `read` | none | none | list of 10 country adapters with `adapter`, `country`, `name`, `module`, `installed`, `description` |
| `invoice_edi_status` | `read` | none | `invoice_id` | `invoice_id`, `name`, `country`, `adapter`, `applicable`, `state`, `is_signed`, `legal_identifier`, `errors`, `documents` |
| `invoice_edi_send` | `billing` | none | `invoice_id`, `adapter` (optional) | updated EDI status dict |
| `invoice_edi_cancel` | `billing` | none | `invoice_id`, `reason`, `cancellation_type`, `replacement_uuid` | updated EDI status dict |
| `invoice_edi_download` | `read` | none | `invoice_id`, `file_format` (`xml`) | `invoice_id`, `filename`, `format`, `content_base64`, `file_size` |

- `module` must name an installed module of `ir.module.module`, otherwise `not_found`
  (404); `query`, `module` (a string), `overwrite` (a boolean) and `limit` (a non-negative
  integer) have their types checked like the other parameters.

- `model` must name a model of the registry, otherwise `not_found` (404). `read` reports
  in `missing` the `ids` that do not exist; `write` and `unlink` refuse the whole call with
  `not_found` when one is missing.
- `limit` defaults to `default_limit` when absent or below 1 and is capped at `max_limit`.
  Both come from `ir.config_parameter` (`mcp_server_multiplataform.default_limit` and
  `mcp_server_multiplataform.max_limit`) and default to 25 and 100; a value that is not an
  integer falls back to the default and anything below 1 becomes 1. `capabilities` returns
  both, with the user, the scopes, the permission lines in force and the active actions
  whose scope the key has and for which it holds an `action` permission.
- `call_action` calls the method of the action **on the records `ids`** with `kwargs` as
  keyword arguments only, and returns the method's result JSON-encoded. The method must be
  callable on the model, must not start with `_` and must not be one of `browse`, `copy`,
  `create`, `env`, `exists`, `fetch`, `filtered`, `load`, `mapped`, `name_create`,
  `name_search`, `read`, `read_group`, `search`, `search_count`, `search_fetch`,
  `search_read`, `sorted`, `sudo`, `unlink`, `update`, `with_company`, `with_context`,
  `with_env`, `with_prefetch`, `with_su`, `with_user`, `write` (`ACTION_DENYLIST`): these
  bypass the record set or the access rules. The model already refuses a `method` that is
  not a lowercase identifier.
- **Confirmation gate**: when the action has `confirmation_required`, the client must send
  `"confirmed": true` (exactly the boolean). Otherwise the call stops before anything runs
  with `confirmation_required` (409) and a `details` object describing the action.

### Errors

| Code | HTTP | Answered when |
| --- | --- | --- |
| `payload_too_large` | 413 | the body exceeds 1 MiB (`controllers/main.py`) |
| `invalid_request` | 400 | the body is not a JSON object; unknown `operation`; a parameter has the wrong type (`model`, `action`, `module`, `query`, `order`: strings; `fields`: list of strings; `domain`: list; `ids`: list of integers; `limit`, `offset`: non-negative integers; `overwrite`: boolean; `kwargs`, `values`: objects); `values` or `kwargs` is not an object; negative `offset`; a denied action method; a `capability_find` `query` without a run of 3 alphanumeric characters; a description with errors on `register_actions_from_description` (`details.errors` lists them); or the ORM raised a `ValueError` (bad domain, unknown field), in which case the client only gets `Invalid request parameters` |
| `no_policy` | 403 | the key has no active policy |
| `scope_required` | 403 | the key has no scope at all (`capabilities`) or lacks the scope of the operation or of the action |
| `permission_denied` | 403 | no permission line grants the operation on the model |
| `not_found` | 404 | unknown model; unknown or archived action; a record of `ids` is missing on `write` or `unlink`; unknown or not installed `module` |
| `confirmation_required` | 409 | the action needs `confirmed` and the client did not send it |
| `access_error` | 403 | Odoo raised `AccessError` while running the operation |
| `validation_error` | 400 | Odoo raised `ValidationError` or `UserError`; the message is meant for the user and is passed on |
| `unexpected_error` | 500 | any other exception; the client gets a generic text with the `request_id`, the detail goes to the server log and the audit entry |

A token that Odoo's bearer authentication rejects is answered by Odoo with 401 (the test
suite asserts it), not by this module. Messages of the 500 errors and of internal 400s are
generic (`mcp_exceptions.py`): the real text is in the server log and the audit entry.

`GET /mcp_multiplat/health` is public and answers
`{"status": "ok", "module": "mcp_server_multiplataform"}`; it reads no database data and
tells no version.

## Worked example

With a key holding the `read` and `write` scopes, `read` and `action` permission lines on
`res.partner`, and an action `archive_partner` (model `res.partner`, method `action_archive`,
scope `write`, flagged `confirmation_required`):

```bash
BASE=https://example.com
H=(-H "Authorization: Bearer $MCP_KEY" -H "Content-Type: application/json")

# What may this key do?
curl -s -X POST $BASE/mcp_multiplat/call "${H[@]}" -d '{"operation": "capabilities"}'

# Search: first five partners named like "azure", two fields only
curl -s -X POST $BASE/mcp_multiplat/call "${H[@]}" -d '{
  "operation": "search_read", "model": "res.partner",
  "domain": [["name", "ilike", "azure"]], "fields": ["id", "email"],
  "limit": 5, "order": "name"}'
```

The search answers `{"ok": true, "result": {"records": [{"id": 7, "email":
"azure@example.com"}], "total": 1, "limit": 5, "offset": 0}, "request_id": "3f2a..."}`.

```bash
# Action without the confirmation: stopped with 409, nothing ran
curl -s -X POST $BASE/mcp_multiplat/call "${H[@]}" \
  -d '{"operation": "call_action", "action": "archive_partner", "ids": [7]}'
```

```json
{"ok": false, "error": {"code": "confirmation_required",
 "message": "The action 'archive_partner' requires the confirmation of the user.",
 "details": {"action": "archive_partner", "description": "...", "model": "res.partner",
             "ids": [7], "destructive": false, "confirmation_required": true}},
 "request_id": "3f2b..."}
```

```bash
# The same call once the user confirmed
curl -s -X POST $BASE/mcp_multiplat/call "${H[@]}" \
  -d '{"operation": "call_action", "action": "archive_partner", "ids": [7], "confirmed": true}'
# {"ok": true, "result": {"result": null, "ids": [7]}, "request_id": "3f2c..."}
```

## Module descriptions at runtime

Every installed module can be described to the key's client (`mcp_module_description.py`,
`ir_module_module.py`). `module_describe` returns the description in force with its
`source`:

1. `curated`: a file shipped inside this module, `data/module_descriptions/<name>.mcp.json`
   (the standard modules; nobody edits Odoo's own code).
2. `own`: the module's own `static/description/mcp.json` (custom modules).
3. `auto`: no file, so the description is built from the registry: the models the module
   defines or extends (name, purpose, identifiers, up to 12 key fields, states), the
   `type="object"` buttons of their form views as actions, its reports and its groups.
   Workflows, integrations, examples and dependencies are not inferred.

A `curated` or `own` file passes a light structural gate only (object, `schema_version`
1, `module`, `summary`, list sections, model names, action names and workflow
cross-references): with errors it is returned as is with `errors` filled. The JSON
Schema validation of the Python package stays in `odoo-mcp-multiplat validate-description`
and CI. See [module-description.md](module-description.md).

- **`modules_list`** lists the installed modules (name, short description, state) sorted by
  name, narrowed by a case-insensitive `query` on the name or the short description.
  `description_source` is `curated`, `own` or `auto`; `models` and `actions` count the
  objects and actions of a `curated` or `own` file and are 0 for `auto`, because the
  discovery never runs for the whole list.
- **`module_describe`** returns the description plus `registered_actions`: the names of
  the `mcp.action` rows with `source = module` named `<module>_<action>`, i.e. the actions
  of this module that `call_action` can run (with an `action` permission line).
- **`capability_find`** answers *which module should I use?* Every installed module is
  indexed with its short description, the plain text of its manifest description (1000
  characters), the names and descriptions of its models (`ir.model`), and for `curated`
  or `own` files the summary, tags, purposes, action names, titles and descriptions, report
  descriptions and example requests. The `query` is cut into lowercase tokens of at
  least 3 alphanumeric characters; each token scores once per module with the weight of
  its best text: 3 for an action name or title, 2 for a tag, a model name or its
  description, 1 elsewhere. Matches are sorted by score, then module name, limited by
  `limit` (default 10, capped at `max_limit`) and each lists up to 5 `matched` texts.
- **`description_draft`** (scope `admin`) returns the `auto` description of an installed
  module as a `draft` to review, save as `static/description/mcp.json` in the module and
  validate with the CLI; nothing is written anywhere.
- **`register_actions_from_description`** (scope `admin`) upserts the `actions` of the
  description into `mcp.action`. **Naming rule: the registry name is `<module>_<action>`**
  (for instance `account_post`), so two modules cannot collide; the description becomes
  `[<module>] <action description>`, `model` is the action's (inherited) model, `method`
  and the three flags are copied, `scope` is `write` and `source` is `module`. A missing
  action is `created`, an existing one is `updated` with `overwrite: true` or else
  `skipped`; an action whose model is not a registered model goes to `invalid` with a
  reason and is never created. A description with errors (or none) is refused with
  `invalid_request` and `details.errors`. The operation runs as the user of the key like
  every other one: creating actions also needs the Odoo rights of that user (an MCP
  Administrator), a plain MCP user holding the `admin` scope gets `access_error`.

```bash
# Which module handles invoices?
curl -s -X POST $BASE/mcp_multiplat/call "${H[@]}" \
  -d '{"operation": "capability_find", "query": "post customer invoice", "limit": 3}'
# {"ok": true, "result": {"matches": [{"module": "account", "score": 6, ...}]}, ...}

# Register the actions of the account description (key with the admin scope)
curl -s -X POST $BASE/mcp_multiplat/call "${H[@]}" \
  -d '{"operation": "register_actions_from_description", "module": "account"}'
# {"ok": true, "result": {"created": ["account_post", "account_reset_to_draft", ...],
#  "updated": [], "skipped": [], "invalid": []}, "request_id": "..."}
```

## Audit log

One `mcp.audit.log` entry per request, written with `sudo()` so a plain user's call is
logged too (`mcp_executor.py`, `mcp_audit_log.py`). Fields: `request_id`, `create_date`,
`user_id` and `apikey_id` (the owner and the key), `scope_codes` (comma-separated),
`operation`, `model`, `res_id` (the first id, or the created record), `action_name`,
`payload`, `result_summary`, `success`, `error_code`, `error_message` and `duration_ms`.
Requests rejected before the executor (413, non-object body, no policy) are audited by the
controller with the user and the error only: no key, scope, operation or payload.

- **Redacted**: in `payload` and `result_summary`, every key named `key` or containing
  `password`, `passwd`, `secret`, `token`, `apikey`, `api_key`, `access_key`, `private_key`,
  `credential` or `authorization` (case, `-` and space insensitive) is dropped with its
  value, and strings are cut at 500 characters. `result_summary` is the JSON of the result,
  also cut at 500 characters. The bearer token travels in the header, never in `payload`.
- **Not redacted**: `error_message` keeps the full text of the failure, including internal
  exception texts.
- **Who reads it**: MCP Administrators only (read-only ACL, no record rule, read-only views
  under *MCP › Audit Log*). Nobody edits or deletes entries from the interface.

## Running the tests

```bash
tests/odoo/run_odoo_tests.sh 18                      # Odoo 18 (default)
tests/odoo/run_odoo_tests.sh 18 --test-tags /mcp_server_multiplataform:test_mcp_executor
```

The script (`tests/odoo/run_odoo_tests.sh`, see `tests/odoo/README.md`) starts a
throw-away `postgres:16` and the official `odoo:<version>` image on a private Docker
network, installs the module into a fresh `test` database with `--test-enable
--test-tags /mcp_server_multiplataform --stop-after-init`, exits with Odoo's exit code and
removes both containers. Nothing is installed on the host and no `.venv` is created. The
suite holds eleven test modules of `TransactionCase` and `HttpCase` tests tagged
`at_install`; CI ([ci.md](ci.md)) does not run them. Only Odoo 18 has been exercised so
far; the 18/19/20 Docker matrix is planned with the CI work of T7. The module operations
are covered by `TestMcpModuleOperations` (`test_mcp_controller.py`, `post_install`) and
by the module operation cases of `test_mcp_executor.py`.

## Compatibility notes

One code base serves 18, 19 and 20; `mcp_compat.py` holds the runtime switches.

- **Route authentication**: `auth="bearer"` on the three versions. Only on 20 does the
  route pass `bearer_scope="mcp_multiplat"` (`BEARER_ROUTE_KWARGS`) and the wizard tag the
  key with that scope (`API_KEY_SCOPE_FOR_MCP`), because 20 requires a scope on every key
  and compares it exactly; 18 and 19 get a global key and no route argument.
- **Key duration**: `max_api_key_duration_days` reads `all_group_ids` on `res.users` when
  the field exists (19 and later) and `groups_id` otherwise.
- **`@api.private`**: `dispatch` (`mcp.executor`) and `find_for_token`
  (`mcp.key.policy`) carry it, so the only way into them is the controller, not RPC.
- **Current user**: the controller reads `request.env.uid`.
- **Test helper**: `create_user` (`tests/mcp_test_common.py`) writes `group_ids` or
  `groups_id` on `res.users`; `test_admin_menus_are_restricted`
  (`tests/test_mcp_security.py`) still reads `menu.groups_id`, the field 19 and 20 rename
  to `group_ids`, and must be adapted before the matrix runs.
