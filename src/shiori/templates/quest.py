import json
import sys

# Input: one JSON object per line and file, {"path": …, "content": …}.
# Output: one JSON object per line and chunk. `embed` is searched, `payload` is returned.
for row in sys.stdin:
    file = json.loads(row)
    for quest in json.loads(file["content"])["quests"]:
        print(
            json.dumps(
                {
                    "path": file["path"],
                    "anchor": f"quests/{quest['id']}",
                    "embed": f"{quest['title']}. {quest['summary']}",
                    "payload": quest,
                }
            )
        )
