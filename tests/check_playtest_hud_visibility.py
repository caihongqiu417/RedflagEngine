"""从试玩配置打开子目录里的维修间，复查被图片盖住的提示。只修改临时项目。"""
import asyncio
import base64
import os
import shutil
import sys

from mcp import ClientSession, StdioServerParameters, stdio_client

from check_playtest_hud_return import ROOT, finish_play, play, playtest
from check_playtest_iteration import prepare_project


def make_room():
    project = prepare_project()
    scenes = project / "assets/scenes"
    for area in ("East", "West"):
        (scenes / area).mkdir()
        shutil.copyfile(scenes / "Valve.redflag", scenes / area / "Room.redflag")

    # 复用维修站的进度条图片。暂时把它画在文字上方，制造“阀门已开，提示被挡住”的情况。
    ui = project / "assets/ui"
    shutil.copyfile(ROOT / "RedflagForge/assets/ui/station/Bar.png", ui / "Bar.png")
    path = ui / "panel.yaml"
    layout = path.read_text(encoding="utf8")
    cover = '  - {Sprite: panel, Anchor: [0, 0], Position: [38, 52], Size: [275, 32], HideWhen: ""}\n'
    path.write_text("Sprites: {panel: Bar.png}\n" + layout.rstrip() + "\n" + cover, encoding="utf8")

    profile = project / "assets/playtests/valve.json"
    settings = playtest.read_json(profile)
    settings["editable"]["walk_speed"]["asset"] = "assets/scenes/East/Room.redflag"
    # 每 0.25 秒截一张。允许事件前后各隔半秒，15 来自本样例正常与暗字的实拍对照。
    settings["checks"]["hud_changes"] = [
        dict(text="prompt", event="valve_open", entity=settings["actor"], within_s=0.5, min_delta=15)]
    playtest.write_json(profile, settings)
    return project


async def exercise(project, client):
    async def call(tool, **args):
        reply = await client.call_tool(tool, args)
        assert not reply.is_error, reply.content
        return reply.structured_content

    await call("get_capabilities")
    await call("get_workflow", topic="playtest")
    profile = await call("inspect_playtest_profile", profile="valve.json")
    asset = profile["editable"]["walk_speed"]["asset"]
    deps = (await call("scene_dependencies", scene=asset))["assets"]
    scene = next(row["asset"] for row in deps if "scene" in row["used_by"])
    layout = next(row["asset"] for row in deps if row["asset"].endswith("panel.yaml"))
    assert scene == asset and scene in next(row["used_by"] for row in deps if row["asset"] == layout)

    async def run(name):
        session = await call("begin_playtest", scene=name, intent="开阀后检查提示有没有更新。")
        assert session["scene"] == scene, session
        folder = playtest.run_folder(project, session["session"])
        try:
            assert session["capture_interval_s"] == 0.25, session
            await asyncio.to_thread(play, folder, profile)
        finally:
            await asyncio.to_thread(finish_play, folder)
        report = await call("evaluate_playtest", session=folder.name, profile="valve.json")
        result = report["current"]
        assert result["events"].get("valve_open") == 1, result
        print(folder.name, result["hud_changes"], flush=True)
        return folder.name, result

    before, blocked = await run(scene)
    assert [item["kind"] for item in blocked["findings"]] == ["hud_change_too_small"], blocked
    assert blocked["hud_changes"][0]["delta"] == 0

    # 从布局读到遮挡文字的图片。提示不为空时隐藏图片，保留手工选定的位置和字号。
    doc = await call("inspect_ui_layout", layout=layout)
    panel = next(e for e in doc["Elements"] if e.get("Sprite") == "panel")
    operation = dict(asset=layout, field=["Elements", {"Sprite": "panel"}, "HideWhen"],
                     before=panel["HideWhen"], after="prompt")
    edit = await call("propose_asset_change", intent="操作提示出现时，隐藏挡住它的进度条。", operations=[operation])

    path = project / layout
    original = path.read_bytes()
    conflict = original.replace(b'HideWhen: ""', b'HideWhen: "help"')
    path.write_bytes(conflict)
    rejected = await client.call_tool("apply_asset_change", {"change": edit["id"]})
    assert rejected.is_error and "help" in rejected.content[0].text and path.read_bytes() == conflict

    # 作者撤回同字段修改，保留另一处手工说明。应用与撤销都只能动 HideWhen。
    manual = "# 作者保留这一行。\n".encode() + original
    path.write_bytes(manual)
    # 上一局还没有这条说明。按修改前实际保存的文件再跑一次，避免混用两个版本。
    baseline, blocked = await run(scene)
    assert blocked["hud_changes"][0]["delta"] == 0 and blocked["verdict"] == "findings"
    await call("apply_asset_change", change=edit["id"])
    assert path.read_bytes() == manual.replace(b'HideWhen: ""', b'HideWhen: "prompt"')
    after, fixed = await run("East/Room.redflag")
    assert fixed["verdict"] == "met_checks", fixed

    case = "valve-prompt"
    record = dict(session=after, baseline=before, change=edit["id"], profile="valve.json")
    stale = await client.call_tool("publish_creation_review", dict(case=case, description={"playtest": record}))
    assert stale.is_error and "panel.yaml" in stale.content[0].text
    assert not (project / "output/validation" / case).exists()
    record["baseline"] = baseline
    await call("publish_creation_review", case=case, description={"playtest": record})
    review = await call("get_creation_review", case=case)
    assert scene in review["intent"]
    assert [e["file"] for e in review["evidence"][:4]] == [
        f"{key}-event-1-{side}-detail.png" for key in ("baseline", "session") for side in ("before", "after")]
    await call("apply_asset_change", change=edit["id"], undo=True)
    assert path.read_bytes() == manual

    # 原始局仍在本机，MCP 读取局部图时只给归档文件名与当时记录的区域。
    for key, result in (("baseline", blocked), ("session", fixed)):
        for side in ("before", "after"):
            stem = f"{key}-event-1-{side}"
            region = result["hud_changes"][0]["region"]
            reply = await client.call_tool("read_review_image", dict(case=case, file=stem + ".jpg", region=region))
            assert not reply.is_error, reply.content
            local = project / "output/validation" / case / (stem + "-detail.png")
            assert local.read_bytes() == base64.b64decode(reply.content[1].data)
    print("PASS  nested scene, prompt update, conflict, review and undo")


async def main():
    project = make_room()
    print(project, flush=True)
    service = StdioServerParameters(command=sys.executable, args=["-X", "utf8", str(ROOT / "scripts/redflag_mcp/server.py")],
                                    env=dict(os.environ, REDFLAG_PROJECT=str(project), REDFLAG_CAPTURE_EVERY="0.25"))
    async with stdio_client(service) as streams, ClientSession(*streams) as client:
        await client.initialize()
        await exercise(project, client)


if __name__ == "__main__":
    asyncio.run(main())
