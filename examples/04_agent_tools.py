"""Tool calling (function calling) – the basis of agents."""
import json
import os

from openai import OpenAI

client = OpenAI(base_url=os.environ["LLM_API_BASE"], api_key=os.environ["LLM_API_KEY"], max_retries=8)

def get_weather(city: str) -> dict:
    return {"city": city, "temp_c": 3, "conditions": "drizzle"}  # a fake

tools = [{"type": "function", "function": {
    "name": "get_weather", "description": "Current weather in a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]

messages = [{"role": "user", "content": "Do I need an umbrella in London today?"}]
for _ in range(5):                       # hard step limit – the agent cannot loop forever
    r = client.chat.completions.create(model="qwen-coder", messages=messages, tools=tools, max_tokens=300)
    msg = r.choices[0].message
    if not msg.tool_calls:
        print(msg.content)
        break
    messages.append(msg)
    for call in msg.tool_calls:
        result = get_weather(**json.loads(call.function.arguments))
        messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)})
