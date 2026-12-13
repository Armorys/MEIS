# Examples

All example data is fictional.

```bash
meis init
meis mem add --scene 用户 --text "示例用户偏好深色主题" --source "示例"
meis mem search "深色"
meis method add check-first --summary "动手前先查现有实现" --source "示例"
meis playbook add zip-encoding --trigger "解压中文文件名乱码" \
  --steps "检查 zip UTF-8 标记；用带标记的工具重新打包" --verify "Python zipfile 解压文件名正确"
meis doctor
```
