# ハーネス自身のスクリプトの `.venv`

Outlook やファイル検索のスキルのスクリプトは、ハーネスのフォルダ(`.config\opencode\`)直下の `.venv` で動く(各スキルの `run.bat` がここを探す)。ここは、プロジェクトの `.venv` とは別。作り方は、ハーネスのフォルダで次のとおり。パッケージは `requirements.lock` にあるものだけを入れる。

```
python -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r requirements.lock
```
