INSERT INTO auto_responses (keyword, response) VALUES
('法克', '真的完全法克'),
('全對', '全對'),
('cl3', '好'),
('1257204103973568624', '是會誇我的好人|是作者好朋友'),
('1468930913684422795', 'hi|你好|叫你爹幹啥'),
('871271188817661992', '是福瑞|可能是福瑞|絕對是福瑞')
ON CONFLICT (keyword) 
DO UPDATE SET response = EXCLUDED.response;