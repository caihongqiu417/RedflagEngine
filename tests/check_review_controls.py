"""在空项目制作一个字段修改，交给正式 ImGui 按钮应用、撤销，并在实时会话测试接管和批注。"""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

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
    asset_changes.confirm_trial(project, change["id"], session, "b")
    return change["id"]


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
        assert data["feedback"]["entity"]=="101",data
        (ROOT/"output/validation/creation-review/controls.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
