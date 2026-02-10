from flashtext.keyword import KeywordProcessor 
unified_processor = KeywordProcessor()

unified_processor.add_keyword("颈椎",["脊柱","颈椎"])

x=unified_processor.extract_keywords("颈椎平扫未见明显异常。", span_info=True)
y=unified_processor.extract_keywords("颈椎MRI平扫未见明显异常。", span_info=True)
print(x,y)