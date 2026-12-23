import json


def snapshot_reply(args, info):
    commits = info["commits"]
    head = info.get("headRefOid", commits[-1]["oid"])
    if tuple(args[:2]) == ("pr", "view"):
        return json.dumps(dict(title=info.get("title", ""), body=info.get("body", ""), headRefOid=head))
    pull = {"headRefOid": head}
    for key in ("commits", "files", "comments", "reviews"):
        nodes = [{"commit": c} for c in commits] if key == "commits" else info.get(key, [])
        pull[key] = dict(totalCount=len(nodes), nodes=nodes, pageInfo=dict(hasNextPage=False, endCursor=None))
    return json.dumps(dict(data=dict(repository=dict(pullRequest=pull))))
