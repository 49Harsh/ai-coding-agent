const mongoose = require('mongoose');

const NoteSchema = mongoose.Schema({
    title: {
        type: String,
        default: 'Untitled Note',
        trim: true
    },
    content: {
        type: String,
        required: [true, 'Note content cannot be empty']
    },
    category: {
        type: String,
        default: 'general',
        trim: true,
        lowercase: true,
        index: true
    },
    tags: {
        type: [String],
        default: [],
        // dedupe + lowercase + trim every tag at write time
        set: (arr) => Array.from(new Set(
            (arr || [])
                .filter((t) => typeof t === 'string')
                .map((t) => t.trim().toLowerCase())
                .filter(Boolean)
        ))
    }
}, {
    timestamps: true
});

// Text index powers the free-text search across title/content/tags.
NoteSchema.index({ title: 'text', content: 'text', tags: 'text' });

module.exports = mongoose.model('Note', NoteSchema);
