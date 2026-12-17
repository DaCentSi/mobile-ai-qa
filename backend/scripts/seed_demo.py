"""演示数据初始化脚本：建演示账号 + 知识库 + 示例文档并完成入库。

作用：新环境第一次跑时，不用手动注册、建库、上传，执行本脚本后
直接用 demo@example.com / demo123456 登录就能提问演示。
幂等设计：重复运行不会重复建数据。lite / 完整模式都能用，
连哪个数据库由 .env 的 DATABASE_URL 决定。
用法：cd backend && python scripts/seed_demo.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select

from app import storage
from app.config import get_settings
from app.db import init_db, make_engine, make_session_factory
from app.ingestion import ingest_document
from app.models import Document, KnowledgeBase, User
from app.security import hash_password

DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo123456"
KB_NAME = "IoT 设备运维知识库"
DOC_FILENAME = "ble-iot-troubleshooting.md"

SAMPLE_DOC = """# BLE / IoT 设备故障排查手册

## 1. 蓝牙连接频繁断开（BLE disconnect）

蓝牙低功耗（BLE）连接频繁断开是最常见的现场问题，排查顺序如下。
第一，检查连接参数：连接间隔（connection interval）过小会增加功耗和
射频冲突，过大则导致响应延迟；监督超时（supervision timeout）必须
大于连接间隔的数倍，推荐监督超时设置为连接间隔的 6 倍以上，否则
短暂的信号遮挡就会触发断连。第二，检查信号强度 RSSI：当 RSSI 低于
-85 dBm 时连接稳定性明显下降，应缩短设备与网关的距离，或避开金属
机柜、电梯井道等强遮挡环境。第三，检查同频干扰：Wi-Fi 的 2.4GHz
信道与 BLE 广播信道（37、38、39）重叠，现场应将 Wi-Fi 固定在
1、6、11 信道并降低发射功率。第四，检查手机端问题：Android 部分
机型在息屏后会限制蓝牙扫描和连接，应引导用户将应用加入电池优化
白名单；iOS 则要注意后台模式下扫描必须指定 Service UUID。

## 2. 设备配网失败（Wi-Fi provisioning）

Wi-Fi 配网失败通常分为三类。第一类是路由器兼容性：设备仅支持
2.4GHz 频段时，手机连接 5GHz 网络会导致配网超时，应提示用户切换
到 2.4GHz SSID，或在路由器上关闭双频合一。第二类是密码错误或特殊
字符：SSID 和密码中包含中文或特殊符号时，部分固件的编码处理有
缺陷，建议使用英文 SSID。第三类是 DHCP 分配失败：设备拿到 IP 前
断开 AP 模式，应检查路由器地址池是否耗尽，并确认设备固件在
DHCP 超时后有重试逻辑。配网日志中出现 AUTH_FAIL 多为密码问题，
出现 NO_AP_FOUND 多为频段或信号问题，出现 DHCP_TIMEOUT 则查
路由器侧。

## 3. Modbus 通信超时

Modbus RTU 通信超时的常见原因：波特率、校验位、停止位与从站配置
不一致；RS-485 总线终端电阻未接或重复接入，导致信号反射；从站
地址冲突，多个设备使用相同地址会造成响应冲突。排查时先用调试
工具单点直连从站，确认寄存器地址和功能码正确，再逐步接入总线。
Modbus TCP 场景下还要检查网关的连接数上限，旧连接未释放会占满
连接池，表现为新请求全部超时。

## 4. OTA 升级失败与回滚

OTA 升级失败时设备应自动回滚到上一版本固件。设计要点：双分区
（A/B partition）存储，新固件写入备用分区并校验 CRC 或签名后才
切换启动标志；升级过程中断电不能变砖，bootloader 必须能检测
未完成的升级并回退。升级包下载使用断点续传，分片大小建议
4KB 到 16KB，每片校验后再请求下一片。现场排查 OTA 失败先看
错误码：下载阶段失败多为网络问题，校验失败多为包损坏或版本
不匹配，切换启动失败则查分区表和 bootloader 版本。

## 5. gRPC / Protobuf 通信问题

移动端与网关之间使用 gRPC 时，常见问题是连接被中间网络设备
回收：长时间无数据流时 NAT 会清除映射表，应开启 HTTP/2
keepalive ping，间隔建议 30 秒。Protobuf 字段变更必须保持
向后兼容：不要复用已删除字段的编号，新增字段使用 optional
语义，枚举新增值时旧客户端要能处理未知值。流式接口断开后
客户端应做指数退避重连，初始 1 秒、最大 30 秒，并带随机抖动
避免雪崩。

## 6. English summary

Most BLE disconnects in the field are caused by supervision timeout
misconfiguration, weak RSSI below -85 dBm, or 2.4 GHz Wi-Fi
interference. Wi-Fi provisioning failures are usually 5 GHz band
mismatch, wrong passwords, or DHCP exhaustion. Always check the
error code first: AUTH_FAIL means credentials, NO_AP_FOUND means
band or signal, DHCP_TIMEOUT means router-side addressing.
"""


# 主流程：建演示用户 -> 建知识库 -> 存示例文档 -> 同步入库。
# 每步都先查后建，所以重复运行不会产生重复数据（幂等）。
def main() -> None:
    settings = get_settings()
    engine = make_engine(settings)
    init_db(engine, settings)
    session_factory = make_session_factory(engine)

    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
        if user is None:
            user = User(
                email=DEMO_EMAIL,
                password_hash=hash_password(DEMO_PASSWORD),
                display_name="Demo User",
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            print(f"created demo user {DEMO_EMAIL}")
        else:
            print(f"demo user {DEMO_EMAIL} already exists")

        kb = db.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.owner_id == user.id, KnowledgeBase.name == KB_NAME
            )
        )
        if kb is None:
            kb = KnowledgeBase(
                owner_id=user.id,
                name=KB_NAME,
                description="BLE / Wi-Fi / Modbus / OTA 现场故障排查示例文档",
            )
            db.add(kb)
            db.commit()
            db.refresh(kb)
            print(f"created knowledge base '{KB_NAME}' ({kb.id})")

        doc = db.scalar(
            select(Document).where(
                Document.knowledge_base_id == kb.id,
                Document.filename == DOC_FILENAME,
            )
        )
        if doc is not None and doc.status == "ready":
            print(f"sample document already ingested ({doc.chunk_count} chunks)")
            document_id = None
        else:
            if doc is None:
                data = SAMPLE_DOC.encode("utf-8")
                doc = Document(
                    knowledge_base_id=kb.id,
                    filename=DOC_FILENAME,
                    content_type="text/markdown",
                    size_bytes=len(data),
                    status="pending",
                )
                db.add(doc)
                db.flush()
                doc.storage_key = storage.make_key(kb.id, doc.id, DOC_FILENAME)
                storage.save_file(settings, doc.storage_key, data)
                db.commit()
            document_id = doc.id

    if document_id:
        ingest_document(session_factory, settings, document_id)
        with session_factory() as db:
            doc = db.get(Document, document_id)
            print(f"ingested sample document: status={doc.status}, chunks={doc.chunk_count}")
            if doc.error:
                print(f"error: {doc.error}")

    print(f"\nDemo login: {DEMO_EMAIL} / {DEMO_PASSWORD}")
    print(f"Database: {settings.database_kind}, mock LLM: {settings.use_mock_llm}, "
          f"mock embedding: {settings.use_mock_embedding}")


if __name__ == "__main__":
    main()
