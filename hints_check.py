import pandas as pd
import json

df = pd.read_json('hints.json', )
df = df['hits']['hits']