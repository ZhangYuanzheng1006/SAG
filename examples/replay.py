"""单个合成请求的内存回放。输入是已核验的事件，无网络、文件写入或远程操作。"""
from dataclasses import dataclass, field
import json
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


@dataclass
class Atlas:
    project: str
    page: str
    board_version: int
    local_bindings: dict
    request: tuple = ()
    message: str = ""
    run: str = ""
    starts: int = 0
    status: str = "idle"
    last_seq: int = 0
    receipt: str = ""
    published: str = ""
    locator: str = ""
    session: tuple = ()
    visible: bool = True
    pages: set = field(default_factory=set)

    def __post_init__(self):
        self.pages.add(self.page)

    def apply(self, event):
        op = event["op"]
        if op == "revoke":
            self.visible = False
            self.published = ""
            self.locator = ""
            self.session = ()
            return "撤回共享视图"
        require(self.visible, "视图不可用")
        if op == "search":
            return "、".join(event["evidence"]) + "，" + event["gap"]
        if op == "submit":
            key = (event["request"], event["target"], event["action"], event["artifact"])
            if self.request:
                require(key == self.request and event["message"] == self.message, "请求冲突")
                return f"重复投递，沿用 {self.message}"
            require(key[2] == "verify" and all(key) and event["message"], "仅演示只读核对")
            self.request = key
            self.message = event["message"]
            self.status = "queued"
            return f"收件 {self.message}"
        if op == "start":
            require(self.message and event["message"] == self.message and event["run"], "投递不匹配")
            if self.run:
                require(event["run"] == self.run, "同一投递不能另启执行")
                return f"沿用 {self.run}"
            self.run = event["run"]
            self.starts += 1
            self.status = "running"
            return f"签收并启动 {self.run}"
        if op == "turn":
            require(event["base"] == self.page and event["page"] not in self.pages, "页版本冲突")
            self.page = event["page"]
            self.pages.add(self.page)
            return "换页，保留原任务"
        if op == "report":
            return self.report(event)
        if op == "sync":
            require(self.receipt and event["receipt"] == self.receipt, "缺少已核对的收据")
            base, version = event["base"], event["version"]
            locator = event["locator"]
            require(isinstance(locator, str) and locator.strip(), "缺少窗口引用")
            require(version == base + 1, "缺少卡片增量")
            if version == self.board_version and self.published == self.receipt:
                require(locator == self.locator, "同版卡片内容冲突")
                return "卡片已同步"
            require(base == self.board_version, "需要重取卡片基线")
            self.board_version = version
            self.published = self.receipt
            self.locator = locator
            self.session = ()
            return f"卡片已关联 {self.published}"
        if op == "resume":
            require(self.published and event["version"] == self.board_version, "请先刷新卡片")
            location = event["session"]
            require(isinstance(location, list) and len(location) == 4
                    and all(isinstance(x, str) and x.strip() for x in location), "缺少会话定位")
            require(self.local_bindings.get(self.locator) == location, "未核实原生会话")
            self.session = tuple(location)
            return "仅展示续接位置 " + " / ".join(location)
        raise ValueError("未知事件")

    def report(self, event):
        require(self.run and event["run"] == self.run, "执行不匹配")
        seq, status, receipt = event["seq"], event["status"], event.get("receipt", "")
        require(type(seq) is int and seq > 0, "无效回执序号")
        if seq < self.last_seq:
            return "忽略旧回执"
        if seq == self.last_seq:
            require((status, receipt) == (self.status, self.receipt), "同序号内容冲突")
            return "回执已登记"
        transitions = {
            "running": {"running", "cancelling", "uncertain", "failed", "succeeded"},
            "cancelling": {"cancelled", "uncertain", "succeeded"},
            "uncertain": {"cancelled", "failed", "succeeded"},
        }
        require(status in transitions.get(self.status, ()), "非法状态转换")
        if status == "succeeded":
            require(receipt == "merge-" + self.request[3], "缺少目标收据")
        else:
            require(not receipt, "未核实交付")
        self.last_seq, self.status, self.receipt = seq, status, receipt
        return f"收到执行回执 {receipt or status}"


def scenario():
    data = json.loads(Path(__file__).with_name("atlas.json").read_text(encoding="utf-8"))
    events = data.pop("events")
    return Atlas(**data), events


if __name__ == "__main__":
    state, events = scenario()
    for index, event in enumerate(events, start=1):
        result = state.apply(event)
        if not state.visible:
            print(f"{index}. 视图不可用")
            continue
        print(f"{index}. {event['device']} · {result}")
        print(f"   {state.page} | {state.run or '—'} {state.status} | "
              f"{state.project}@{state.board_version} | 启动 {state.starts} 次")
