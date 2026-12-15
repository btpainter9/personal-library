# Personal Library

A private, Goodreads-style shelf that runs on your Mac.

## Start it
In Terminal:

    cd ~/Downloads/personal-library   # wherever you put it
    ./start.sh

The first run downloads a few components. If macOS offers to install "command line developer tools",
accept, then run it again. Your browser opens at http://localhost:8000. Ctrl+C stops the app.

## Search & filter your books
The box at the top of the main page searches your library (title, author, ISBN, notes) within your active filters.
In the sidebar, you can select at most one **Reading Status** (`Read`, `Want to Read`, or `Currently Reading`),
and select multiple **Genres** and **Other Tags** at once.

## Tags & bulk editing
- **Genres** and **Other Tags** are grouped separately below **Reading Status** in both the sidebar and each book's details.
- Use **Edit tags** to add, rename, re-categorize (Genre vs. Other tag), or delete tags.
- Click **Select books** in the toolbar to multi-select books and add or remove tags across all selected books at once.

## Add books
Click "+ Add book" to search online.
Ratings allow half stars: click the left half of a star.
- **Amazon link / ISBN / title:** paste into the Add a book window. Print-book links contain the ISBN.
  Kindle and audiobook links don't, so you pick from a title search.
- **iPhone:** click "+ Add book", then "Scan with iPhone", point the phone camera at the QR code, tap "Choose photos" (select as many as you like) or
  "Take a photo". Check the results, then tap "Add all". Keep the page open until they are added.

Phone and Mac need the same Wi-Fi. If macOS asks to allow incoming connections, choose Allow.

## Reviews
Open a book and click "Write review". The editor has a formatting toolbar and live preview
(Cmd+S save, Cmd+B bold, Cmd+I italic, Cmd+K link). Each review is a Markdown file in
`~/Documents/bookReviews`. You can read or edit them in any app. Removing a book keeps its file.
Raw HTML is shown as plain text.


## Ownership
Turn on "I own this book" when adding a book, or later from the book's window. The sidebar can show
Owned or Not owned books. It is off by default; when batch scanning, "I own all of these" turns it
on for the whole batch.
