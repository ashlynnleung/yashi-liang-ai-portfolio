from ollama import generate
model='deepseek-r1:1.5b'

response=generate(model,'how are you')
print('deepseek:',response['response'])