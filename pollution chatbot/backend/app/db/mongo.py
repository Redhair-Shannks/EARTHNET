from pymongo import MongoClient
import os
from dotenv import load_dotenv

load_dotenv()

MONGO_URI = os.getenv("MONGO_URI") or "mongodb://localhost:27017"  # an empty MONGO_URI= line counts as unset

client = MongoClient(MONGO_URI)

# Same database the Express app uses: MONGO_DB_NAME if set, otherwise the
# database named in the URI, otherwise "test" (Mongoose's default).
db = client[os.getenv("MONGO_DB_NAME") or client.get_default_database(default="test").name]

industries_col = db["industries"]
reports_col = db["monitoringreports"]
warnings_col = db["industrywarnings"]
regions_col = db["regions"]
forecasts_col = db["forecasts"]
# Upload records written by Express (status: processing | ready | failed).
documents_col = db[os.getenv("DOCUMENTS_MONGO_COLLECTION", "uploaded_documents")]
