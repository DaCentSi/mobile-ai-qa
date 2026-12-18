"""演示数据初始化脚本：建演示账号 + 知识库 + 示例文档并完成入库。

【这个脚本是什么、从哪开始执行】
它不是接口，是一个独立运行的命令行脚本。在终端执行
    cd backend && python scripts/seed_demo.py
Python 解释器从文件第一行开始自上而下执行：先跑 import 和常量定义，
最后执行文件末尾的 if __name__ == "__main__": main()，
于是真正干活的是 main() 函数（详见文件末尾注释）。

作用：新环境第一次跑时，不用手动注册、建库、上传，执行本脚本后
直接用 demo@example.com / demo123456 登录就能提问演示。
幂等设计：重复运行不会重复建数据。lite / 完整模式都能用，
连哪个数据库由 .env 的 DATABASE_URL 决定。
用法：cd backend && python scripts/seed_demo.py
"""

# os：操作系统相关标准库，这里用它拼路径（os.path.join/dirname）。
import os
# sys：解释器相关标准库，这里用 sys.path 调整模块搜索路径（见下）。
import sys

# 【关键一行】把 backend/ 目录加入模块搜索路径。
# 原因：脚本在 backend/scripts/ 里直接运行时，Python 默认只在
# scripts/ 目录找模块，找不到上一级的 app 包，下面 from app import ...
# 就会报 ModuleNotFoundError。这行把 backend/ 插到搜索路径最前面解决。
# 拆解：__file__ 是本脚本的路径；os.path.dirname(__file__) 是 scripts/ 目录；
# os.path.join(..., "..") 拼出上一级 backend/；sys.path.insert(0, ...) 插入路径表开头。
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# select：SQLAlchemy 查询构造器，用 Python 代码拼 SELECT 查询，
# 下面用它按邮箱/名称查"演示数据是否已存在"（幂等判断）。
from sqlalchemy import select

# 下面导入本工程 app 包的零件（路径已由上面那行打通）：
# storage：文件存储（存示例文档原件到本地磁盘或 MinIO）。
from app import storage
# get_settings：读取 .env 配置（数据库地址、模型配置等），见 app/config.py。
from app.config import get_settings
# db.py 的三个函数：make_engine 建数据库连接引擎，
# init_db 建表（不存在才建），make_session_factory 造会话工厂。
from app.db import init_db, make_engine, make_session_factory
# ingest_document：文档入库流水线（解析->切分->向量化->存库），
# 脚本里同步调用它，等入库完成才继续，方便立刻验证结果。
from app.ingestion import ingest_document
# models.py 的表类：Document 文档、KnowledgeBase 知识库、User 用户。
from app.models import Document, KnowledgeBase, User
# hash_password：把明文密码哈希后存库（数据库里永远不存明文）。
from app.security import hash_password

# 演示账号与示例数据的固定标识。集中写成常量（全大写是 Python 约定，
# 表示"不要改的值"），下面各步都引用它们，避免字符串写错对不上。
DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo123456"
KB_NAME = "IoT 设备运维知识库"
DOC_FILENAME = "ble-iot-troubleshooting.md"

# 示例文档全文：三引号字符串可以跨多行，内容就是一篇 Markdown 手册，
# 入库后提问"蓝牙为什么频繁断开"就能检索到第 1 节并引用回答。
# 注意这是普通字符串常量，脚本加载时只是把文本放进内存，不做任何处理。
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
# -> None 表示函数不返回有意义的值（只打印过程），是类型标注。
def main() -> None:
    # 第 0 步：准备配置和数据库连接。
    settings = get_settings()                 # 读 .env 配置（决定连 SQLite 还是 PostgreSQL）
    engine = make_engine(settings)            # 创建数据库引擎（连接池）
    init_db(engine, settings)                 # 建表：表不存在才创建，已存在不影响数据
    session_factory = make_session_factory(engine)  # 会话工厂：调用它得到一个数据库会话

    # with ... as db：打开一个数据库会话，用完自动关闭（上下文管理器，
    # 类似 Java 的 try-with-resources）。下面查/建用户、知识库、文档都在这个会话里。
    with session_factory() as db:
        # 第 1 步：演示用户。先按邮箱查，查不到才创建（幂等）。
        # db.scalar(查询) 执行查询并返回第一行第一个对象，没有则返回 None。
        user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
        if user is None:  # is None 是判断"空值"的标准写法（不用 ==）
            user = User(
                email=DEMO_EMAIL,
                password_hash=hash_password(DEMO_PASSWORD),  # 存哈希不存明文
                display_name="Demo User",
            )
            db.add(user)       # 加入会话待插入
            db.commit()        # 提交落库
            db.refresh(user)   # 刷新拿到数据库生成的 user.id，后面建库要用
            # f-string：{} 里变量替换进字符串，打印进度给运行脚本的人看。
            print(f"created demo user {DEMO_EMAIL}")
        else:
            print(f"demo user {DEMO_EMAIL} already exists")

        # 第 2 步：示例知识库。按"归属用户 + 名称"查，查不到才创建。
        # where 里两个条件用逗号分隔表示同时满足（AND）。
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
            db.refresh(kb)  # 拿到 kb.id，下面建文档要用
            print(f"created knowledge base '{KB_NAME}' ({kb.id})")

        # 第 3 步：示例文档。按"所属知识库 + 文件名"查现有记录。
        doc = db.scalar(
            select(Document).where(
                Document.knowledge_base_id == kb.id,
                Document.filename == DOC_FILENAME,
            )
        )
        # 已存在且入库成功（ready）：什么都不用做，document_id 置空表示跳过入库。
        if doc is not None and doc.status == "ready":
            print(f"sample document already ingested ({doc.chunk_count} chunks)")
            document_id = None
        else:
            # 文档记录还不存在：新建记录并把示例文本存成文件。
            if doc is None:
                # 把示例文本编码成 UTF-8 字节串（存文件和算大小都按字节）。
                data = SAMPLE_DOC.encode("utf-8")
                doc = Document(
                    knowledge_base_id=kb.id,
                    filename=DOC_FILENAME,
                    content_type="text/markdown",
                    size_bytes=len(data),
                    status="pending",  # 待入库，稍后同步执行入库流水线
                )
                db.add(doc)
                # flush：先发 SQL 不提交，为的是让数据库生成 doc.id，
                # 下一步拼存储路径要用 id。
                db.flush()
                doc.storage_key = storage.make_key(kb.id, doc.id, DOC_FILENAME)
                storage.save_file(settings, doc.storage_key, data)  # 存原件
                db.commit()
            # 记录要入库的文档 id（新建的或之前失败待重试的都走这里）。
            document_id = doc.id

    # 第 4 步：在会话外同步执行入库（解析->切分->向量化->存切片）。
    # 放会话外是因为 ingest_document 内部会自己开会话更新状态，
    # 且耗时较长，不占着上面的会话。document_id 为空说明已入库，跳过。
    if document_id:
        ingest_document(session_factory, settings, document_id)
        # 入库后新开会话查最终状态，打印给运行者确认。
        with session_factory() as db:
            doc = db.get(Document, document_id)  # 按主键 id 直接取一行
            print(f"ingested sample document: status={doc.status}, chunks={doc.chunk_count}")
            if doc.error:  # 入库失败时把错误原因打出来方便排查
                print(f"error: {doc.error}")

    # 最后打印登录信息和当前模式，方便照着登录 App 验证。
    # \n 是换行符；settings.database_kind 是 sqlite/postgresql，
    # use_mock_llm/use_mock_embedding 表示是否在用离线 Mock 模型。
    print(f"\nDemo login: {DEMO_EMAIL} / {DEMO_PASSWORD}")
    print(f"Database: {settings.database_kind}, mock LLM: {settings.use_mock_llm}, "
          f"mock embedding: {settings.use_mock_embedding}")


# 【脚本入口】if __name__ == "__main__" 是 Python 的固定写法：
# - 直接运行本文件（python scripts/seed_demo.py）时，__name__ 等于
#   "__main__"，于是调用 main() 真正执行；
# - 若本文件被别的代码 import，__name__ 是模块名，main() 不会自动跑，
#   避免"导入即执行"的副作用。
# 所以本脚本的执行顺序是：自上而下跑 import 和常量定义 -> 定义 main
# （定义不执行函数体）-> 最后这行触发 main() 干活。
if __name__ == "__main__":
    main()
