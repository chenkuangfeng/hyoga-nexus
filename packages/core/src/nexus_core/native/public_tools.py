"""Native 公开目录。操作名仍是持久化、审计和审批使用的最小授权单位。"""

BASE = ("read", "write", "edit", "shell", "grep", "glob", "plan", "skill")
ACTIONS = {
    "read": {"file": "read_file", "output": "read_tool_output", "skill_file": "read_skill_file"},
    "write": {"file": "write_file"},
    "edit": {"file": "edit_file"},
    "shell": {"run": "bash", "start": "job_start", "wait": "job_wait", "cancel": "job_cancel",
              "skill_script": "run_skill"},
    "grep": {"search": "search_files"},
    "glob": {"list": "list_files"},
    "plan": {"plan": "todo"},
    "skill": {"search": "search_skills", "load": "load_skill"},
    "web_search": {"search": "web_search"},
    "web_fetch": {"fetch": "web_fetch"},
    "ask_user": {"ask": "ask_user"},
    "task": {"delegate": "delegate_task"},
    "memory": {"read": "read_memory", "search": "search_memory", "propose": "propose_memory_draft",
               "consolidate": "consolidate_memory"},
    "history": {"search": "search_conversations", "read": "read_conversation"},
    "knowledge": {"search": "search_knowledge", "list": "list_documents", "read": "read_document",
                  "find": "find_chunks", "outline": "document_outline", "graph": "query_knowledge_graph"},
    "schedule": {"list": "schedule_list", "manage": "schedule_manage"},
}
INTERNAL = ("save_checkpoint", "manage_skill", "save_skill", "rollback_skill", "analyze_image")

# 创建和打开草稿共享一项写权限。目录供配置开关使用，执行时仍逐次校验原操作。
SKILL_AUTHORING = {"create": "manage_skill", "edit": "manage_skill", "save": "save_skill"}
CATALOG_ACTIONS = {**ACTIONS, "skill": {**ACTIONS["skill"], **SKILL_AUTHORING}}
