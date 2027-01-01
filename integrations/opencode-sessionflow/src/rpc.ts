import { Rpc } from "@opencode/plugin/rpc";

// Mirrors voyager/host_adapters/opencode.py::rpc_contract().
// Schema is intentionally plain JSON Schema so no extra validator is needed.
const object = (properties: Record<string, any>, required: string[] = []) => ({
  type: "object",
  properties,
  required,
  additionalProperties: false,
});
const str = { type: "string" };
const result = object({ result: { type: "object" } }, ["result"]);

export const SessionFlow = Rpc.define({
  id: "sessionflow",
  methods: {
    sidebar_projects: {
      input: object({ q: str }),
      output: result,
      errors: {},
    },
    sidebar_chats: {
      input: object({ project: str, q: str, provider: str }),
      output: result,
      errors: {},
    },
    sidebar_session: {
      input: object({ session_id: str, cursor: str, limit: { type: "integer" } }, ["session_id"]),
      output: result,
      errors: {},
    },
    sidebar_shared: {
      input: object({
        thread_id: str,
        cursor: str,
        limit: { type: "integer" },
        include_system: { type: "boolean" },
      }, ["thread_id"]),
      output: result,
      errors: {},
    },
    prepare_native_chat: {
      input: object({ thread_id: str, session_id: str, directory: str }),
      output: result,
      errors: {},
    },
    import_native_chat: {
      input: object({ thread_id: str, directory: str, execute: { type: "boolean" } }, ["thread_id"]),
      output: result,
      errors: {},
    },
    sidebar_status: {
      input: object({}),
      output: result,
      errors: {},
    },
  },
  events: {},
});
