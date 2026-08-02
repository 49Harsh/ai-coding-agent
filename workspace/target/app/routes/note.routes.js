module.exports = (app) => {
    const notes = require('../controllers/note.controller.js');

    // Create a new Note
    app.post('/notes', notes.create);

    // Retrieve all Notes (with ?q=, ?tag=, ?category=, ?page=, ?limit=)
    app.get('/notes', notes.findAll);

    // Faceted counts: distinct tags + categories with usage counts
    app.get('/notes/facets', notes.findFacets);

    // Retrieve a single Note with noteId
    app.get('/notes/:noteId', notes.findOne);

    // Update a Note with noteId
    app.put('/notes/:noteId', notes.update);

    // Delete a Note with noteId
    app.delete('/notes/:noteId', notes.delete);
};
