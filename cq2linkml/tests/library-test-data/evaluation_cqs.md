# 固定验收问题（评估夹具）

| CQ_ID | 验收问题 | 应表达或回答的内容 | answerability |
|-------|---------|-------------------|--------------|
| FQ-01 | 哪些读者借阅了哪些图书？ | R001–B001、R001–B002、R002–B001，可通过借阅记录关联查询 | answerable |
| FQ-02 | 每本图书的书名是什么？ | B001、B003 都叫《深度学习》，B002 叫《机器学习》；B001 与 B003 是不同对象 | answerable |
| FQ-03 | 每条借阅记录属于哪个读者、涉及哪本图书？ | L001–R001–B001；L002–R001–B002；L003–R002–B001 | answerable |
| FQ-04 | 每条借阅记录的借阅日期是什么？ | L001：2026-09-01；L002：2026-09-03；L003：2026-09-12 | answerable |
| FQ-05 | 哪些借阅记录提供了归还日期？ | L001 提供 2026-09-10；L002、L003 未提供，不能推断为未归还 | partially_answerable |
| FQ-06 | 本材料提供了哪些关于 B003 的借阅记录？ | 没有提供，不能据此断言 B003 从未被借阅 | unanswerable_from_material |

## 最小领域结构

期望的最小结构：
- 类：Reader（读者）、Book（图书）、BorrowingRecord（借阅记录）
- 对象属性：BorrowingRecord → Reader（所属读者）、BorrowingRecord → Book（涉及图书）
- 数据属性：Reader.readerId、Reader.name、Book.shelfId、Book.title、BorrowingRecord.borrowingId、BorrowingRecord.borrowDate、BorrowingRecord.returnDate（可选）

> 注意：这不是硬编码期望。模型可以采用语义等价的命名或结构，但不能缺少读者、图书、借阅记录这三个基本类的表达。
