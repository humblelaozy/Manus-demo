import os

print(f"当前工作目录: {os.getcwd()}")
files = os.listdir('.')
print(f"目录下的文件: {files}")

if ".env" in files:
    print("--- .env 内容开始 ---")
    with open(".env", "r", encoding="utf-8") as f:
        print(f.read())
    print("--- .env 内容结束 ---")
else:
    print("❌ 找不到 .env 文件")
