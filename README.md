# Tourism Mapper

## Project setup

### 1. Clone the repository

```bash
git clone https://github.com/JosefAnthony/tourism-mapper.git
cd tourism-mapper
```

### 2. Create and activate a virtual environment

**Windows:**

```bash
python -m venv venv
venv\Scripts\activate
```

**macOS/Linux:**

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy the example environment file:

**Windows:**

```bash
copy .env.example .env
```

**macOS/Linux:**

```bash
cp .env.example .env
```

Update `.env` with your configuration if needed. The default development setup
uses local authentication and does not publish changes to Wikimedia.

### 5. Run the application

```bash
python app.py
```

Open http://127.0.0.1:5000 in your browser.
