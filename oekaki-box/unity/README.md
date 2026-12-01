# Cluster の美術館ワールドに、作品を飾る(Unity)

## Unity 6000.2.6f2 と Cluster Creator Kit で使うために

Cluster の公式ドキュメント([Installing Unity](https://docs.cluster.mu/creatorkit/en/installation/install-unity/))では、**Creator Kit 3.0.0 以降の推奨は、Unity 6000.2.6f2** です。そのバージョンで使えるように、次の点に注意してください。

**環境の用意**
1. Unity Hub から、**Unity 6000.2.6f2** と、追加モジュールを入れます。macOS は、Android Build Support、iOS Build Support、Windows Build Support (Mono)。Windows は、Android、iOS、Mac Build Support (Mono)。
2. プロジェクトは、公式の[テンプレート](https://github.com/ClusterVR/ClusterCreatorKitTemplate)から始めるのが、安全です。自分で作るなら、**「3D (Built-In Render Pipeline)」**を選びます。**URP と HDRP は、Creator Kit が対応していません。**
3. 古い Unity 2021.3.4f1 のプロジェクトを、更新する場合は、先に Creator Kit を **v3.3.0** に更新してから、Unity Hub でエディターのバージョンを変えます。そのあと、Creator Kit を最新にします([Updating Unity](https://docs.cluster.mu/creatorkit/en/installation/update-unity/))。更新の前に、**プロジェクトの、バックアップ**を取ってください。

**このスクリプトを、使うときの決まり**(公式の[Unity specifications details](https://docs.cluster.mu/creatorkit/en/world/unity-spec/)より)
- **エディタ用のスクリプトは、使えます。** `Assets/Editor/` に置いた C# は、アップロードに含まれず、ワールドの動作にも、影響しません(「Editor フォルダの、補助ツールには、C# を使ってよい」と書かれています)。
- **ワールドの中で動く C# は、動きません。** アプリが対応しているものだけです。このスクリプトは、エディタの中で、額縁や3Dを並べるだけで、ワールドには、C# を持ち込みません。
- **描画は、Built-in Render Pipeline です。** 材質は、Standard や Unlit/Texture など、**Built-in のシェーダー**を使います。URP のシェーダーは、使いません。
- **透明(AlphaBlend)は、スマホで重い**ので、避けます([Graphics](https://docs.cluster.mu/creatorkit/en/world/unity-spec/graphics/))。作品は、透明を使わない、ふつうの不透明の材質が、おすすめです。
- **アップロードは、Android(Quest を含む)・iOS・Windows・Mac の、4つの版が、それぞれ作られます**([Unity specifications details](https://docs.cluster.mu/creatorkit/en/world/unity-spec/))。スマホ・Quest の画像を小さくする設定が、このスクリプトに入っています(「画像の最大サイズ(スマホ・Quest)」、既定 512)。
- **文字は、画像にした説明板(`plate.png`)を、おすすめします。** 旧式の `TextMesh` は、Cluster の対応が、確認できていません。文字の部品を使うなら、公式が対応している TextMesh Pro(`com.unity.ugui` 2.0.0)を使います([Available assets](https://docs.cluster.mu/creatorkit/en/world/unity-spec/asset/))。

**3Dの取り込みについて**
- このリポジトリの、`export_for_unity.py` が作る **OBJ + 画像(JPEG)**は、パッケージを追加せずに、Unity に入り、**Built-in の材質**で、表示できます。Cluster では、この方式をおすすめします。
- **GLB を glTFast で Unity に取り込み、Creator Kit で Cluster にアップロードできることは、作者の環境(Unity 6000.2.6f2 + Creator Kit)で確認済みです。** 手早い方法として、使えます。
  - 注意点: 画像の縮小や、三角形の数の確認は、行われません。ワールドが重いときは、Tripo の `face_limit` を下げて、作り直してください。
  - 説明板に、旧式の `TextMesh` を使う場合は、Cluster での対応を、確認できていません。文字を画像にした説明板(`plate.png`)が、安全です。

**うまくいかないとき**
- Unity 6 で、スクリプトに、エラーが出たら、Console のメッセージを、そのまま、教えてください。
- 容量や三角形の数の、具体的な上限は、公式のドキュメントでは、見つけられませんでした。アップロードの最初の段階(World validation)で、検査されます。エラーが出たら、内容を見て、画像を小さく、または、三角形を減らしてください。


届いた作品を、タイトル・作者・コメント付きで飾ります。
- **2D**:額縁に入れて、壁に(額縁を置く壁: 15 か所)
- **3D**:台座の上に(台座: 10 か所)。説明板も一緒に

**Unity のスクリプトは、まだ実機で動かしていません。** 最初は、テスト用のワールドで試してください。

## 全体の流れ
1. 手元の Mac で、飾る作品と飾り方を選んで、展示用のファイルを作る(`tools/export_for_unity.py`)
2. Unity に、ファイルとスクリプトを入れて、メニューから並べる
3. Cluster Creator Kit で、いつもどおりワールドをアップロードする

## 1. 展示用のファイルを作る(Mac)
```bash
cd ~/AHanaiLab.github.io/oekaki-box
pip3 install pillow
./fetch.sh                                   # 最新の作品を取り込む
python3 tools/export_for_unity.py curate     # 飾る作品を選ぶ表を作る
```
`unity_export/curation.csv` を、Excel かスプレッドシートで開いて、直します。

| 列 | 内容 |
|---|---|
| **展示方法** | `額縁`(2Dだけ) / `3D`(3Dだけ) / `両方` / `N`(飾らない)。3Dがない作品は、`額縁` か `N` だけ |
| **額縁の番号** | 何番の壁に飾るか(1〜15)。**空欄なら、順番に自動で割り当て** |
| **台座の番号** | 何番の台座に飾るか(1〜10)。空欄なら自動 |
| **タイトル・ニックネーム・コメント** | 誤字などを直せます。タイトルが空の作品は、「無題」と表示されます |

- 初めの値は、3Dがある作品が `両方`、ない作品が `額縁` です。**枠(額縁15・台座10)を超えると、`curate` が警告を出して、`build` がエラーで止まります。**「展示方法」を `N` にするなどして、枠に収めてください。
- **不適切な内容や、個人情報が入ったコメントは、ここで外すか、書き換えてください。**
- 番号が重なったり、範囲の外だったりすると、`build` がエラーで教えます。
- 枠の数を変えるときは、`--frames 15 --pedestals 10` で指定します。
- もう一度 `curate` を実行しても、直した内容は消えません。新しく届いた作品だけが、表に足されます。

直したら、保存して、次を実行します。
```bash
python3 tools/export_for_unity.py build
```
`unity_export/` に、`Works` フォルダと `works.json` ができます。
- 絵(`art.png`)と、説明板(`plate.png`。タイトル・作者・コメントを画像にしたもの)
- 3D:`model.obj` と `model_tex.jpg`。**Tripo の GLB を、Unity にそのまま入る形に変換**します(足元の中心が原点、高さ 1)。追加のパッケージは要りません。
- 最後に、合計の大きさと、3Dの三角形の合計が出ます。ワールドの上限と、見比べてください。

ワールドを軽くしたいときは、`--max-size 768`(絵)や `--model-tex-size 512`(3Dの色の画像)を付けます。

## 2. Unity で飾る
1. `Works` フォルダと `works.json` を、Unity の `Assets/OekakiWorks/` に入れます。
2. `unity/Editor/OekakiGalleryBuilder.cs` を、`Assets/Editor/` に入れます。
3. **額縁のプレハブ**を作ります(最初の1回だけ)。
   - 空の GameObject を作って、`OekakiFrame` と名前を付けます。
   - その子に、Quad を2つ作って、名前を `Picture` と `Plate` にします。
   - (任意)額縁の見た目に、薄い Cube を子に作って、`Frame` と名前を付けます。絵の後ろに置くと、絵の大きさに合わせて、自動で伸び縮みします。
   - Project にドラッグして、プレハブにします。
4. **材質**を1つ用意します(`Create > Material`)。絵・説明板・3Dのすべてに、この材質をもとに使います。色がそのまま出る Unlit 系がおすすめです(3Dは、明るさの影響を受けたいなら、Standard など)。**Cluster のワールドで使えるシェーダーかは、Creator Kit の案内で確認してください。**
5. **置き場所**を決めます。
   - **額縁**:空の GameObject の子に、空の GameObject を15個並べて、壁に置きます。**上から1番、2番、…**の順です。向きは、**青い矢印(Z軸)が壁の方向**になるようにします。
   - **台座**:同じように、10個並べて、台座の上面の中心に置きます。説明板を出したいときは、各台座の子に、`PlateAnchor` という空の GameObject を作って、説明板を置く位置と向きに合わせます。
   - 何もしないと、一列に並びます。(試すときに便利です。)
6. メニューの **Oekaki > ギャラリーを作る** を開いて、材質、額縁のプレハブ、置き場所の親を選んで、ボタンを押します。
   - 作品が増えたら、手順 1 の `curate` と `build` をやり直して、`Works` と `works.json` を入れ替えて、もう一度ボタンを押します。(前のものは、消えて、作り直されます。)
   - 絵が見えない、または裏向きのときは、置き場所の向きを 180 度回してください(Quad は、片面しか見えません)。
   - 3Dが鏡写しや、裏返しに見えるときは、教えてください。変換の向きを直します。

## 3. アップロード
いつもの Cluster Creator Kit の手順で、ワールドをアップロードしてください。

## 確認してほしいこと(私が確認できていないもの)
- **Cluster の制限**:ワールドの容量、画像の大きさ、ポリゴン数、使えるシェーダーの上限は、公式の情報を調べても、見つかりませんでした。Creator Kit の案内で確認してください。
  - 3Dは、1体あたり、最大で約3万の三角形です(Tripo の設定)。10体で、約30万です。重いときは、Tripo の設定の `face_limit` を下げます。
- **Unity と Creator Kit のバージョン**:スクリプトは、標準的な Unity の機能だけを使っています。バージョンで動かない場合は、エラーの内容を教えてください。
- **3D変換**:Tripo の GLB は、1つの形と、1枚の色の画像でできている前提です。変換に失敗すると、どの作品かと理由を、教えてくれます。

## 展示について
- 作品、ニックネーム、コメントは、美術館に公開されます。飾る作品を選ぶとき(`curate` の表)に、内容を必ず確認してください。
