"""在空项目制作一个字段修改，交给正式 ImGui 按钮应用、撤销，并在实时会话测试接管和批注。"""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts/redflag_mcp"))
import asset_changes
import creation_reviews
import playtest


def make_review_link(project, session):
    # 同名案例按不同编号保存。面板必须跳到第二份，才能看见对应的用时。
    for case, seconds in (("a", 8), ("b", 4)):
        folder = creation_reviews.directory(project, case)
        folder.mkdir(parents=True)
        (folder / "time.txt").write_text(str(seconds), encoding="utf8")
        creation_reviews.publish(project, case, dict(
            title="通过走廊", intent="加快脚步", systems=[dict(name="行走", change="调整速度")],
            steps=[dict(action="到门口", expect=f"用时 {seconds} 秒")],
            evidence=[dict(file="time.txt", label="耗时")]))

    (project / "assets/runner.yaml").write_text("Walk: 1\n", encoding="utf8")
    edit = dict(asset="assets/runner.yaml", field=["Walk"], before=1, after=2)
    change = asset_changes.propose(project, "通过走廊", [edit])
    asset_changes.apply(project, change["id"], tested=change["base"], trial=session)
    asset_changes.confirm_trial(project, change["id"], session, "b", published=creation_reviews.read(project, "b"))
    return change["id"]


def make_choice_review(project, case):
    # 这两张测试图只用来区分帧号。第 6 帧故意晚于结果图，便于发现回放仍在跟随最新帧。
    session = playtest.begin(project, "assets/scenes/room.redflag", "查看门口的脚步 " + case, launch=False)
    run = playtest.run_folder(project, session["session"])
    folder = creation_reviews.directory(project, case)
    folder.mkdir(parents=True)
    actors = [dict(id="101", name="操作员")]
    for seq in range(1, 7):
        playtest.append_event(run / "frames.jsonl", dict(seq=seq, seconds=seq * .1, frame_ms=100,
                                                        actors=actors, events=[], inputs=[]))
    playtest.write_json(run / "status.json", dict(state="stopped", seq=6))

    def picture(name, seq, color):
        image = Image.new("RGB", (48, 32), color)
        image.save(run / name)
        image.save(folder / name)
        playtest.append_event(run / "media.jsonl", dict(image=name, seq=seq, seq_end=seq))
        return dict(file=name, seq=seq, seq_end=seq)

    choice = dict(input=7, choice="walk", key="W", allowed=["walk", "open"], state_seq=1,
                  press=3, release=4, peak_m=1.25, events=["arrive"],
                  seen=picture("left.png", 1, "blue"), result=picture("right.png", 5, "orange"))
    if case == "walk":
        choice.update(wait_ms=3250, retries=1)
    elif case == "offline":
        choice.update(wait_ms=850, retries=0)

    # walk 发送对象批注，offline 多发整帧批注。后来补写的只留在原局，stale 沿用旧记录。
    if case != "stale":
        notes = [playtest.feedback(run, 1, "101", "只留在原局的批注")]
        if case == "offline":
            notes.append(playtest.feedback(run, 1, "", "整帧的批注"))
        choice["feedback"] = [{key: note[key] for key in ("id", "seq", "entity")} for note in notes]
        playtest.feedback(run, 5, "101", "后补的批注")

    playtest.write_json(folder / "choices.json", dict(session=session["session"],
                                                      scene_sha256=session["scene_sha256"], choices=[choice]))
    creation_reviews.publish(project, case, dict(
        title="走到门口", intent="检查前进操作", systems=[dict(name="角色", change="前进")],
        steps=[dict(action="按 W", expect="到达门口")],
        evidence=[dict(file="choices.json", label="操作"), dict(file="left.png", label="选择前"),
                  dict(file="right.png", label="松键后")]))
    return run


if __name__=="__main__":
    with TemporaryDirectory(prefix="review-controls-",dir=ROOT/"tmp") as name:
        project=Path(name)
        scenes=project/"assets/scenes"
        scenes.mkdir(parents=True)
        (scenes/"room.redflag").write_text("Scene: Room\nEntities: []\n",encoding="utf8")
        asset=project/"assets/presentation.yaml"
        asset.write_text("Brightness: 18\nCaption: 初稿\n",encoding="utf8")
        change=asset_changes.propose(project,"调整房间亮度",[{"asset":"assets/presentation.yaml","field":["Brightness"],"before":18,"after":30}])
        asset.write_text("Brightness: 18\nCaption: 人工修改\n",encoding="utf8")
        session=playtest.begin(project,"assets/scenes/room.redflag","检查主相机",launch=False)["session"]
        verified = make_review_link(project, session)

        # 发布后拿走这一局的元数据，项目里仍有别的局可供打开。
        make_choice_review(project, "walk")
        missing = make_choice_review(project, "offline")
        (missing / "session.json").rename(project / "archived-session.json")

        # 保留同名同尺寸的有效图片，只换掉原局的第 5 帧，发布的副本仍是橙色。
        stale = make_choice_review(project, "stale")
        Image.new("RGB", (48, 32), "green").save(stale / "right.png")

        speed = project / "assets/speed.yaml"
        speed.write_text("Walk: 1\n", encoding="utf8")
        edit = dict(asset="assets/speed.yaml", field=["Walk"], before=1, after=2)
        trial = asset_changes.propose(project, "试改行走速度", [edit])
        asset_changes.apply(project, trial["id"], tested=trial["base"], trial=session)
        speed.write_text("Walk: 2\nCaption: 作者备注\n", encoding="utf8")

        proc=subprocess.run([str(ROOT/"tests/run_scene_tests.cmd"),"--review-panel",str(project),change["id"],session,trial["id"],verified],cwd=ROOT,
                            stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        output=proc.stdout.decode("utf8",errors="replace")
        print(output)
        proc.check_returncode()
        assert not asset_changes.pending_trials(project)
        assert speed.read_text("utf8") == "Walk: 1\nCaption: 作者备注\n"
        passed=[line[5:] for line in output.splitlines() if line.startswith("PASS ")]
        assert len(passed)>=11,passed
        data={"checks":passed,"feedback":json.loads((project/"captures/playtests"/session/"feedback.jsonl").read_text("utf8"))}
        assert data["feedback"]["id"] == 1 and data["feedback"]["entity"] == "101", data
        (ROOT/"output/validation/creation-review/controls.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
