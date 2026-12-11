import React, { useState, useEffect, useCallback } from 'react';
import toast from 'react-hot-toast';
import { useAuth } from '../contexts/AuthContext';
import { useTheme } from '../contexts/ThemeContext';
import LoadingSpinner from '../components/LoadingSpinner';
import { knowledgeService, categoriesService, companiesService } from '../services/api';
import {
  PlusIcon,
  MagnifyingGlassIcon,
  BookOpenIcon,
  EyeIcon,
  TagIcon,
  QuestionMarkCircleIcon,
  PencilIcon,
  TrashIcon,
  PaperClipIcon,
  GlobeAltIcon,
  LockClosedIcon
} from '@heroicons/react/24/outline';

const emptyForm = {
  title: '',
  content: '',
  summary: '',
  tags: '',
  category_id: '',
  is_faq: false,
  visibility: 'public',
  company_ids: []
};

const formatSize = (bytes) => {
  if (!bytes) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
};

const errorMessage = (error, fallback) => {
  const detail = error?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
};

function KnowledgeBase() {
  const { isAdmin } = useAuth();
  const { classes } = useTheme();
  const [articles, setArticles] = useState([]);
  const [categories, setCategories] = useState([]);
  const [companies, setCompanies] = useState([]);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState('');
  const [selectedCategory, setSelectedCategory] = useState('');
  const [selectedCompany, setSelectedCompany] = useState('');
  const [showFAQOnly, setShowFAQOnly] = useState(false);
  const [showModal, setShowModal] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editingArticle, setEditingArticle] = useState(null);
  const [viewingArticle, setViewingArticle] = useState(null);
  const [formData, setFormData] = useState(emptyForm);
  const [companyFilter, setCompanyFilter] = useState('');
  const [pendingFiles, setPendingFiles] = useState([]);
  const [formAttachments, setFormAttachments] = useState([]);

  const loadArticles = useCallback(async () => {
    try {
      const params = {};
      if (searchTerm) params.search = searchTerm;
      if (selectedCategory) params.category_id = selectedCategory;
      if (showFAQOnly) params.is_faq = true;
      if (selectedCompany) params.company_id = selectedCompany;
      const response = await knowledgeService.getArticles(params);
      setArticles(response.data);
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao carregar artigos'));
    } finally {
      setLoading(false);
    }
  }, [searchTerm, selectedCategory, selectedCompany, showFAQOnly]);

  useEffect(() => {
    const timer = setTimeout(loadArticles, 300);
    return () => clearTimeout(timer);
  }, [loadArticles]);

  useEffect(() => {
    categoriesService.getCategories({ is_active: 'true', limit: 100 })
      .then((r) => setCategories(r.data))
      .catch(() => setCategories([]));
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    const loadAllCompanies = async () => {
      const all = [];
      for (let skip = 0; ; skip += 100) {
        const r = await companiesService.getCompanies({ skip, limit: 100, is_active: true });
        all.push(...r.data);
        if (r.data.length < 100) break;
      }
      setCompanies(all);
    };
    loadAllCompanies().catch(() => setCompanies([]));
  }, [isAdmin]);

  const openArticle = async (article) => {
    try {
      const response = await knowledgeService.getArticle(article.id);
      setViewingArticle(response.data);
      setArticles((prev) => prev.map((a) => (
        a.id === article.id ? { ...a, views_count: response.data.views_count } : a
      )));
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao abrir artigo'));
    }
  };

  const closeModal = () => {
    setShowModal(false);
    setEditingArticle(null);
    setFormData(emptyForm);
    setPendingFiles([]);
    setFormAttachments([]);
    setCompanyFilter('');
  };

  const handleNew = () => {
    setEditingArticle(null);
    setFormData(emptyForm);
    setFormAttachments([]);
    setPendingFiles([]);
    setShowModal(true);
  };

  const handleEdit = async (article) => {
    try {
      const response = await knowledgeService.getArticle(article.id);
      const full = response.data;
      setEditingArticle(full);
      setFormData({
        title: full.title,
        content: full.content,
        summary: full.summary || '',
        tags: full.tags || '',
        category_id: full.category_id ? String(full.category_id) : '',
        is_faq: full.is_faq,
        visibility: full.visibility,
        company_ids: full.company_ids || []
      });
      setFormAttachments(full.attachments || []);
      setPendingFiles([]);
      setShowModal(true);
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao carregar artigo'));
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (formData.visibility === 'restricted' && formData.company_ids.length === 0) {
      toast.error('Selecione ao menos uma empresa para um artigo restrito');
      return;
    }
    const payload = {
      title: formData.title,
      content: formData.content,
      summary: formData.summary || null,
      tags: formData.tags || null,
      category_id: formData.category_id ? Number(formData.category_id) : null,
      is_faq: formData.is_faq,
      visibility: formData.visibility,
      company_ids: formData.visibility === 'restricted' ? formData.company_ids : []
    };

    setSaving(true);
    try {
      const response = editingArticle
        ? await knowledgeService.updateArticle(editingArticle.id, payload)
        : await knowledgeService.createArticle(payload);
      const articleId = response.data.id;

      for (const file of pendingFiles) {
        try {
          await knowledgeService.uploadAttachment(articleId, file);
        } catch (error) {
          toast.error(`${file.name}: ${errorMessage(error, 'falha no upload')}`);
        }
      }

      toast.success(editingArticle ? 'Artigo atualizado' : 'Artigo publicado');
      closeModal();
      loadArticles();
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao salvar artigo'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (article) => {
    if (!window.confirm(`Excluir definitivamente o artigo "${article.title}"?`)) return;
    try {
      await knowledgeService.deleteArticle(article.id);
      toast.success('Artigo excluído');
      loadArticles();
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao excluir artigo'));
    }
  };

  const handleRemoveAttachment = async (attachment) => {
    if (!window.confirm(`Remover o anexo "${attachment.original_filename}"?`)) return;
    try {
      await knowledgeService.deleteAttachment(editingArticle.id, attachment.id);
      setFormAttachments((prev) => prev.filter((a) => a.id !== attachment.id));
    } catch (error) {
      toast.error(errorMessage(error, 'Erro ao remover anexo'));
    }
  };

  const toggleCompany = (id) => {
    setFormData((prev) => ({
      ...prev,
      company_ids: prev.company_ids.includes(id)
        ? prev.company_ids.filter((c) => c !== id)
        : [...prev.company_ids, id]
    }));
  };

  const visibleCompanies = companies.filter((c) =>
    !companyFilter || c.name.toLowerCase().includes(companyFilter.toLowerCase())
  );

  const VisibilityBadge = ({ article }) => (
    article.visibility === 'restricted' ? (
      <span className="inline-flex items-center text-xs px-2 py-0.5 rounded bg-amber-100 text-amber-800">
        <LockClosedIcon className="h-3 w-3 mr-1" />
        {article.companies?.length ? article.companies.map((c) => c.name).join(', ') : 'Restrito'}
      </span>
    ) : (
      <span className="inline-flex items-center text-xs px-2 py-0.5 rounded bg-green-100 text-green-800">
        <GlobeAltIcon className="h-3 w-3 mr-1" />
        Todas as empresas
      </span>
    )
  );

  if (loading) {
    return <LoadingSpinner />;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className={`text-2xl font-bold ${classes.text.primary}`}>
            Base de Conhecimento
          </h1>
          <p className={classes.text.secondary}>
            Artigos, tutoriais e soluções para problemas comuns
          </p>
        </div>
        {isAdmin && (
          <button
            onClick={handleNew}
            className={`inline-flex items-center px-4 py-2 ${classes.button.primary} border border-transparent rounded-md shadow-sm text-sm font-medium focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500`}
          >
            <PlusIcon className="h-4 w-4 mr-2" />
            Novo Artigo
          </button>
        )}
      </div>

      <div className={`${classes.bg.card} p-6 rounded-lg shadow-sm`}>
        <div className={`grid grid-cols-1 gap-4 ${isAdmin ? 'md:grid-cols-5' : 'md:grid-cols-4'}`}>
          <div className="md:col-span-2">
            <div className="relative">
              <MagnifyingGlassIcon className={`absolute left-3 top-3 h-4 w-4 ${classes.text.tertiary}`} />
              <input
                type="text"
                placeholder="Buscar artigos..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className={`pl-10 w-full px-3 py-2 ${classes.input.base} border rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500`}
              />
            </div>
          </div>

          <select
            value={selectedCategory}
            onChange={(e) => setSelectedCategory(e.target.value)}
            className={`w-full px-3 py-2 ${classes.input.base} border rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500`}
          >
            <option value="">Todas as categorias</option>
            {categories.map((category) => (
              <option key={category.id} value={category.id}>{category.name}</option>
            ))}
          </select>

          {isAdmin && (
            <select
              value={selectedCompany}
              onChange={(e) => setSelectedCompany(e.target.value)}
              className={`w-full px-3 py-2 ${classes.input.base} border rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500`}
            >
              <option value="">Todas as empresas</option>
              {companies.map((company) => (
                <option key={company.id} value={company.id}>{company.name}</option>
              ))}
            </select>
          )}

          <div className="flex items-center">
            <input
              type="checkbox"
              id="faq-only"
              checked={showFAQOnly}
              onChange={(e) => setShowFAQOnly(e.target.checked)}
              className="h-4 w-4 text-blue-600 focus:ring-blue-500 border-gray-300 rounded"
            />
            <label htmlFor="faq-only" className={`ml-2 text-sm ${classes.text.primary}`}>
              Apenas FAQ
            </label>
          </div>
        </div>
      </div>

      <div className="space-y-4">
        {articles.map((article) => (
          <div
            key={article.id}
            className={`${classes.bg.card} ${classes.border.primary} border rounded-lg p-6 shadow-sm hover:shadow-md transition-shadow`}
          >
            <div className="flex items-start justify-between">
              <div className="flex-1">
                <div className="flex items-center space-x-2 mb-2">
                  {article.is_faq && <QuestionMarkCircleIcon className="h-5 w-5 text-blue-500" />}
                  <h3
                    className={`text-lg font-medium ${classes.text.primary} cursor-pointer hover:text-blue-600`}
                    onClick={() => openArticle(article)}
                  >
                    {article.title}
                  </h3>
                  {isAdmin && <VisibilityBadge article={article} />}
                </div>

                {article.summary && (
                  <p className={`text-sm ${classes.text.secondary} mb-3`}>{article.summary}</p>
                )}

                <div className="flex items-center space-x-4 text-xs text-gray-500">
                  <div className="flex items-center">
                    <EyeIcon className="h-4 w-4 mr-1" />
                    {article.views_count} visualizações
                  </div>
                  {article.category && (
                    <div className="flex items-center">
                      <TagIcon className="h-4 w-4 mr-1" />
                      {article.category.name}
                    </div>
                  )}
                  {article.attachments_count > 0 && (
                    <div className="flex items-center">
                      <PaperClipIcon className="h-4 w-4 mr-1" />
                      {article.attachments_count} anexo(s)
                    </div>
                  )}
                  {article.author && <span>Por {article.author.full_name}</span>}
                </div>
              </div>

              {isAdmin && (
                <div className="flex space-x-2 ml-4">
                  <button
                    onClick={() => handleEdit(article)}
                    className={`p-1 ${classes.text.secondary}`}
                    title="Editar"
                  >
                    <PencilIcon className="h-4 w-4" />
                  </button>
                  <button
                    onClick={() => handleDelete(article)}
                    className="p-1 text-red-500 hover:text-red-700"
                    title="Excluir"
                  >
                    <TrashIcon className="h-4 w-4" />
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      {articles.length === 0 && (
        <div className={`text-center py-12 ${classes.bg.card} rounded-lg`}>
          <BookOpenIcon className={`mx-auto h-12 w-12 ${classes.text.tertiary}`} />
          <h3 className={`mt-2 text-sm font-medium ${classes.text.primary}`}>
            Nenhum artigo encontrado
          </h3>
          <p className={`mt-1 text-sm ${classes.text.secondary}`}>
            {searchTerm ? 'Tente buscar com outros termos.' : isAdmin ? 'Comece criando um novo artigo.' : 'Nenhum artigo disponível para sua empresa.'}
          </p>
        </div>
      )}

      {showModal && (
        <div className="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50">
          <div className="relative top-10 mx-auto p-5 border w-11/12 md:w-4/5 lg:w-3/4 shadow-lg rounded-md bg-white max-h-screen overflow-y-auto">
            <h3 className="text-lg font-medium text-gray-900 mb-4">
              {editingArticle ? 'Editar Artigo' : 'Novo Artigo'}
            </h3>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-gray-700 mb-2">Título</label>
                  <input
                    type="text"
                    required
                    value={formData.title}
                    onChange={(e) => setFormData({ ...formData, title: e.target.value })}
                    className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-gray-700 mb-2">Categoria</label>
                  <select
                    value={formData.category_id}
                    onChange={(e) => setFormData({ ...formData, category_id: e.target.value })}
                    className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                  >
                    <option value="">Sem categoria</option>
                    {categories.map((category) => (
                      <option key={category.id} value={category.id}>{category.name}</option>
                    ))}
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">Resumo</label>
                <textarea
                  value={formData.summary}
                  onChange={(e) => setFormData({ ...formData, summary: e.target.value })}
                  rows={2}
                  className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                  placeholder="Breve descrição do artigo"
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">Conteúdo</label>
                <textarea
                  required
                  value={formData.content}
                  onChange={(e) => setFormData({ ...formData, content: e.target.value })}
                  rows={14}
                  className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                  placeholder="Conteúdo do artigo..."
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-gray-700 mb-2">
                  Tags (separadas por vírgula)
                </label>
                <input
                  type="text"
                  value={formData.tags}
                  onChange={(e) => setFormData({ ...formData, tags: e.target.value })}
                  className="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                  placeholder="windows, senha, reset, tutorial"
                />
              </div>

              <div className="border border-gray-200 rounded-md p-4 space-y-3">
                <label className="block text-sm font-medium text-gray-700">Quem pode ver este artigo</label>
                <div className="flex flex-col sm:flex-row sm:space-x-6 space-y-2 sm:space-y-0">
                  <label className="inline-flex items-center text-sm text-gray-700">
                    <input
                      type="radio"
                      name="visibility"
                      checked={formData.visibility === 'public'}
                      onChange={() => setFormData({ ...formData, visibility: 'public' })}
                      className="mr-2"
                    />
                    Todas as empresas (geral)
                  </label>
                  <label className="inline-flex items-center text-sm text-gray-700">
                    <input
                      type="radio"
                      name="visibility"
                      checked={formData.visibility === 'restricted'}
                      onChange={() => setFormData({ ...formData, visibility: 'restricted' })}
                      className="mr-2"
                    />
                    Somente empresas selecionadas
                  </label>
                </div>

                {formData.visibility === 'restricted' && (
                  <div className="space-y-2">
                    <input
                      type="text"
                      value={companyFilter}
                      onChange={(e) => setCompanyFilter(e.target.value)}
                      placeholder="Filtrar empresas..."
                      className="w-full px-3 py-2 border border-gray-300 rounded-md text-sm"
                    />
                    <div className="max-h-48 overflow-y-auto border border-gray-200 rounded-md divide-y">
                      {visibleCompanies.map((company) => (
                        <label key={company.id} className="flex items-center px-3 py-2 text-sm text-gray-700 hover:bg-gray-50">
                          <input
                            type="checkbox"
                            checked={formData.company_ids.includes(company.id)}
                            onChange={() => toggleCompany(company.id)}
                            className="mr-2 h-4 w-4"
                          />
                          {company.name}
                        </label>
                      ))}
                      {visibleCompanies.length === 0 && (
                        <p className="px-3 py-2 text-sm text-gray-500">Nenhuma empresa encontrada</p>
                      )}
                    </div>
                    <p className="text-xs text-gray-500">
                      {formData.company_ids.length} empresa(s) selecionada(s)
                    </p>
                  </div>
                )}
              </div>

              <div className="border border-gray-200 rounded-md p-4 space-y-3">
                <label className="block text-sm font-medium text-gray-700">Anexos</label>
                {formAttachments.map((attachment) => (
                  <div key={attachment.id} className="flex items-center justify-between text-sm text-gray-700">
                    <span className="flex items-center">
                      <PaperClipIcon className="h-4 w-4 mr-2" />
                      {attachment.original_filename} ({formatSize(attachment.file_size)})
                    </span>
                    <button
                      type="button"
                      onClick={() => handleRemoveAttachment(attachment)}
                      className="text-red-500 hover:text-red-700"
                    >
                      <TrashIcon className="h-4 w-4" />
                    </button>
                  </div>
                ))}
                {pendingFiles.map((file, index) => (
                  <div key={`${file.name}-${index}`} className="flex items-center justify-between text-sm text-blue-700">
                    <span>{file.name} ({formatSize(file.size)}) - será enviado ao salvar</span>
                    <button
                      type="button"
                      onClick={() => setPendingFiles((prev) => prev.filter((_, i) => i !== index))}
                      className="text-red-500 hover:text-red-700"
                    >
                      <TrashIcon className="h-4 w-4" />
                    </button>
                  </div>
                ))}
                <input
                  type="file"
                  multiple
                  accept=".pdf,.doc,.docx,.txt,.png,.jpg,.jpeg,.gif"
                  onChange={(e) => {
                    setPendingFiles((prev) => [...prev, ...Array.from(e.target.files)]);
                    e.target.value = '';
                  }}
                  className="text-sm"
                />
                <p className="text-xs text-gray-500">
                  Permitidos: pdf, doc, docx, txt, png, jpg, jpeg, gif (até 10 MB cada)
                </p>
              </div>

              <div className="flex items-center">
                <input
                  type="checkbox"
                  id="is_faq"
                  checked={formData.is_faq}
                  onChange={(e) => setFormData({ ...formData, is_faq: e.target.checked })}
                  className="h-4 w-4 text-blue-600 focus:ring-blue-500 border-gray-300 rounded"
                />
                <label htmlFor="is_faq" className="ml-2 text-sm text-gray-700">Marcar como FAQ</label>
              </div>

              <div className="flex justify-end space-x-3 pt-4">
                <button
                  type="button"
                  onClick={closeModal}
                  className="px-4 py-2 bg-gray-300 text-gray-700 rounded-md hover:bg-gray-400"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-2 bg-blue-600 text-white rounded-md hover:bg-blue-700 disabled:opacity-50"
                >
                  {saving ? 'Salvando...' : editingArticle ? 'Atualizar' : 'Publicar'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {viewingArticle && (
        <div className="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50">
          <div className="relative top-10 mx-auto p-5 border w-11/12 md:w-4/5 lg:w-3/4 shadow-lg rounded-md bg-white max-h-screen overflow-y-auto">
            <div className="flex justify-between items-start mb-4">
              <div>
                <h2 className="text-2xl font-bold text-gray-900">{viewingArticle.title}</h2>
                <p className="text-sm text-gray-500 mt-1">
                  {viewingArticle.author ? `Por ${viewingArticle.author.full_name} • ` : ''}
                  {viewingArticle.views_count} visualizações
                </p>
                {isAdmin && <div className="mt-2"><VisibilityBadge article={viewingArticle} /></div>}
              </div>
              <button
                onClick={() => setViewingArticle(null)}
                className="text-gray-400 hover:text-gray-600"
              >
                ✕
              </button>
            </div>

            <div className="prose max-w-none">
              <pre className="whitespace-pre-wrap font-sans text-gray-800">
                {viewingArticle.content}
              </pre>
            </div>

            {viewingArticle.attachments?.length > 0 && (
              <div className="mt-6 pt-4 border-t border-gray-200">
                <h4 className="text-sm font-medium text-gray-700 mb-2">Anexos</h4>
                <ul className="space-y-1">
                  {viewingArticle.attachments.map((attachment) => (
                    <li key={attachment.id}>
                      <a
                        href={knowledgeService.attachmentUrl(viewingArticle.id, attachment.id)}
                        className="inline-flex items-center text-sm text-blue-600 hover:text-blue-800"
                      >
                        <PaperClipIcon className="h-4 w-4 mr-2" />
                        {attachment.original_filename} ({formatSize(attachment.file_size)})
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {viewingArticle.tags && (
              <div className="mt-4 text-sm text-gray-500">Tags: {viewingArticle.tags}</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default KnowledgeBase;
