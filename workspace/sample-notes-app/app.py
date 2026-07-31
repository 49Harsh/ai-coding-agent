"""Simple Notes App - A basic Python notes manager."""

notes = []

def add_note(title, content):
    note = {"id": len(notes) + 1, "title": title, "content": content}
    notes.append(note)
    print("Note added!")
    return note

def get_all_notes():
    if not notes:
        print("No notes found.")
        return []
    for n in notes:
        print(f"[{n['id']}] {n['title']}: {n['content']}")
    return notes

def search_notes(query):
    results = []
    for n in notes:
        if query in n['title'] or query in n['content']:
            results.append(n)
    return results

def delete_note(note_id):
    global notes
    notes = [n for n in notes if n['id'] != note_id]
    print("Deleted.")

if __name__ == "__main__":
    add_note("Shopping", "Buy milk and eggs")
    add_note("Work", "Finish the project report")
    add_note("Ideas", "Build a notes app with search")
    get_all_notes()
    print("\nSearch results for 'project':")
    for r in search_notes("project"):
        print(r)
