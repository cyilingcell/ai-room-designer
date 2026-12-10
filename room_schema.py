from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from door_schema import Door, validate_door_positions
from window_schema import Window, validate_window_positions


# 定义房间数据的填写规则
class Room(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
    )

    room_type: str | None
    width_m: float | None = Field(gt=0)
    depth_m: float | None = Field(gt=0)
    height_m: float | None = Field(gt=0)
    shape: Literal["矩形", "不规则"] | None

    # null 表示门的信息未知；列表记录已确认的向内开门。
    doors: list[Door] | None
    windows: list[Window] | None

    @model_validator(mode="after")
    def check_doors(self):
        validate_door_positions(
            self.width_m, self.depth_m, self.height_m, self.shape, self.doors
        )
        validate_window_positions(
            self.width_m, self.depth_m, self.height_m, self.shape, self.doors, self.windows
        )
        return self


# 直接运行这个文件时，检查已保存的数据
if __name__ == "__main__":
    file_path = Path(__file__).with_name("room-result.json")

    try:
        room = Room.model_validate_json(
            file_path.read_text(encoding="utf-8")
        )
        print("字段和数值规则检查通过。")

        required = ["width_m", "depth_m", "height_m", "shape"]
        missing = [name for name in required if getattr(room, name) is None]

        if missing:
            print("待补充字段：" + "、".join(missing))
        elif room.shape == "矩形":
            print(
                f"矩形房间：宽{room.width_m}米，"
                f"进深{room.depth_m}米，层高{room.height_m}米。"
            )
            print(f"地面面积：{room.width_m * room.depth_m:.2f}平方米。")
            if room.doors is None:
                print("房门信息尚未录入。")
            else:
                print(f"已录入房门：{len(room.doors)}扇。")
                for door in room.doors:
                    print(f"{door.id}：{door.wall}墙，起点偏移{door.offset_m:g}米，洞口{door.width_m:g}×{door.height_m:g}米。")
            if room.windows is None:
                print("窗户信息尚未录入。")
            else:
                print(f"已录入窗户：{len(room.windows)}扇。")
                for window in room.windows:
                    print(f"{window.id}：{window.wall}墙，洞口{window.width_m:g}×{window.height_m:g}米，窗台高{window.sill_height_m:g}米。")
        else:
            print("不规则房间还需要轮廓数据，才能建立准确的外壳。")

    except ValidationError as error:
        print("数据未通过检查：")
        for issue in error.errors(include_input=False, include_url=False):
            field = ".".join(str(part) for part in issue["loc"])
            print(f"{field}: {issue['msg']}")
        raise SystemExit(1)
    except OSError:
        raise SystemExit("无法读取 room-result.json，请确认它与本文件在同一目录。")
