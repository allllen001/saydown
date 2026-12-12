## ADDED Requirements

### Requirement: 修稿不刪改有意思的詞
修稿 SHALL 只刪口頭禪與重複，不得刪除或改寫有意思的詞，Ask 回答 SHALL NOT 加入使用者沒說過的內容。

#### Scenario: 修稿不刪改有意思的詞
- **WHEN** 使用者說「順便帶聯絡簿」
- **THEN** 結果保留「順便」

### Requirement: 中英文之間不加空格
修稿結果 SHALL NOT 在中文字和英文、數字之間加空格；英文詞內的空格 SHALL 保留。

#### Scenario: 中文夾英文
- **WHEN** 使用者說「請同學和PaGamO練習」
- **THEN** 結果是「請同學和PaGamO練習。」，PaGamO 前後沒有空格

### Requirement: 明確列舉時分行編號
使用者口述「第一點、第二點」這類明確列舉時，修稿結果 SHALL 分行並用 1. 2. 編號；沒有明確列舉的句子 SHALL NOT 改成條列。

#### Scenario: 口述兩點
- **WHEN** 使用者說「第一點帶水壺，第二點帶帽子」
- **THEN** 結果分成兩行，開頭分別是「1.」「2.」

### Requirement: 句首口頭禪要刪
句首或停頓處的「那個」「就是」SHALL 被刪除；有意思的「就是」SHALL 保留。

#### Scenario: 句首那個
- **WHEN** 使用者說「那個，明天要交作業」
- **THEN** 結果是「明天要交作業。」