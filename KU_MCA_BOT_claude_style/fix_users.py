import pymongo

client = pymongo.MongoClient('mongodb://localhost:27017/', serverSelectionTimeoutMS=3000)
db = client['kumca_db']
users = db['users']

# Fix: username='Nithin' name='kub24mca023'  →  username='kub24mca023' name='Nithin'
result1 = users.update_one(
    {'username': 'Nithin', 'name': 'kub24mca023'},
    {'$set': {'username': 'kub24mca023', 'name': 'Nithin'}}
)
print(f"Fixed Nithin/kub24mca023: matched={result1.matched_count}, modified={result1.modified_count}")

# Fix: username='Naveen Kumar K N' name='kub24mca024'  →  username='kub24mca024' name='Naveen Kumar K N'
result2 = users.update_one(
    {'username': 'Naveen Kumar K N', 'name': 'kub24mca024'},
    {'$set': {'username': 'kub24mca024', 'name': 'Naveen Kumar K N'}}
)
print(f"Fixed Naveen/kub24mca024: matched={result2.matched_count}, modified={result2.modified_count}")

print("\nUPDATED DB:")
for u in users.find({}, {'username': 1, 'name': 1, 'role': 1, '_id': 0}):
    print(u)
